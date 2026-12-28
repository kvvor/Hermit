"""Groups and their members.

Only the owner of a group changes its name and its members. The owner is an LXMF address, and
every event is an LXMF message with a verified signature. Names are never used for a decision.

The owner numbers all memberships. After each change every member gets the complete list with its
number, called the revision. The highest one counts, so the order of arrival does not matter.

An event that is not allowed is ignored and never answered with details about the group.
"""

import logging
import secrets
import time
from collections.abc import Callable, Iterable
from dataclasses import replace

from hermit.core.contact_service import ContactService
from hermit.core.errors import ValidationError
from hermit.core.event_outbox import EventOutbox, Result
from hermit.core.events import ConversationsChanged, Event, GroupChanged
from hermit.core.protocol import (
    GROUPS,
    MAX_MEMBERS,
    RANDOM_ID_BYTES,
    Change,
    GroupAccept,
    GroupClosed,
    GroupDecline,
    GroupDismissal,
    GroupInvite,
    GroupLeave,
    GroupSnapshot,
    GroupStateRequest,
    Member,
)
from hermit.core.protocol import Event as ProtocolEvent
from hermit.models.group import Group, GroupMember, GroupState, MemberRole, MemberState
from hermit.storage.database import Database
from hermit.storage.group_repository import GroupRepository
from hermit.storage.repositories import MessageRepository
from hermit.utils.validation import short_address, validate_name

log = logging.getLogger(__name__)

EVENT_LIFETIME_SECONDS = 30 * 24 * 60 * 60
REQUEST_LIFETIME_SECONDS = 24 * 60 * 60
#: The same question is not asked again within this time.
REQUEST_INTERVAL_SECONDS = 60.0
#: Minimum time between two answers of the owner to the same member.
ANSWER_INTERVAL_SECONDS = 10.0
#: After this time without news the owner is asked at the next start.
CONFIRMATION_SECONDS = 7 * 24 * 60 * 60
#: Strangers cannot fill the list of conversations with invitations.
MAX_INVITATIONS = 50

#: The user takes part in these groups, or did, and may have messages from them.
_ENDED = (GroupState.LEFT, GroupState.REMOVED, GroupState.CLOSED)


def new_id() -> str:
    """From the secure random source of the operating system."""
    return secrets.token_hex(RANDOM_ID_BYTES)


class GroupService:
    """Membership of groups. Their messages are in :mod:`hermit.core.group_messages`.

    ``handle_*`` methods get the verified sender of an event and run on network threads.
    """

    def __init__(
        self,
        database: Database,
        groups: GroupRepository,
        messages: MessageRepository,
        contacts: ContactService,
        outbox: EventOutbox,
        own_address: str,
        own_name: Callable[[], str],
        max_members: Callable[[], int],
        may_invite: Callable[[str], bool],
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """``may_invite`` applies the privacy settings to the sender of an invitation."""
        self._db = database
        self._groups = groups
        self._messages = messages
        self._contacts = contacts
        self._outbox = outbox
        self._own_address = own_address
        self._own_name = own_name
        self._max_members = max_members
        self._may_invite = may_invite
        self._publish = publish
        self._clock = clock
        self._requested_at: dict[str, float] = {}
        self._next_answer: dict[str, float] = {}
        #: Called with the id of a group after its members were confirmed or it has ended.
        self.on_membership: Callable[[str], None] = lambda _group_id: None
        outbox.on_result(self._on_result)

    def attach(self) -> None:
        """The network is ready. Ask about groups without news for a long time.

        Events of the owner are repeated for a limited time. Whoever was away for longer may have
        missed one.
        """
        now = self._clock()
        for group in self._groups.with_state(GroupState.ACTIVE):
            is_old = now - group.updated_at > CONFIRMATION_SECONDS
            if not self.is_owner(group) and (group.is_uncertain or is_old):
                self.request_state(group.id)

    # --- Reading ----------------------------------------------------------------------------------

    def get(self, group_id: str) -> Group | None:
        return self._groups.get(group_id)

    def is_owner(self, group: Group) -> bool:
        return group.owner_address == self._own_address

    @property
    def own_address(self) -> str:
        return self._own_address

    def is_own_address(self, address: str) -> bool:
        return address == self._own_address

    def members(self, group_id: str) -> list[GroupMember]:
        """Current members, including this profile."""
        return self._groups.members(group_id, MemberState.ACTIVE)

    def invitations(self, group_id: str) -> list[GroupMember]:
        """Invited users who have not joined. Only the owner knows them."""
        return self._groups.members(
            group_id,
            MemberState.INVITED,
            MemberState.DECLINED,
            MemberState.EXPIRED,
            MemberState.UNSUPPORTED,
        )

    def is_invitation_delivered(self, member: GroupMember) -> bool:
        return not self._outbox.is_waiting(member.address, _topic(member.group_id))

    def names(self, group_id: str) -> dict[str, str]:
        """Names of the owner and of all present and former members by address.

        The user's own name for a contact is used if there is one. Everybody can choose any name
        for themselves, so other names come with a part of the address.
        """
        names = {}
        for member in self._groups.members(group_id):
            contact = self._contacts.get(member.address)
            if contact is not None and self._contacts.is_accepted(member.address):
                names[member.address] = contact.display_name
            elif member.address == self._own_address:
                names[member.address] = member.display_name
            else:
                names[member.address] = f"{member.display_name} ({short_address(member.address)})"
        group = self._groups.get(group_id)
        if group is not None and group.owner_address not in names:  # An invitation.
            address = group.owner_address
            contact = self._contacts.get(address) if self._contacts.is_accepted(address) else None
            names[address] = contact.display_name if contact else short_address(address)
        return names

    def shares_group_with(self, address: str) -> bool:
        return self._groups.shares_group_with(address)

    def is_member(self, group_id: str, address: str) -> bool:
        """True if the address belongs to a group in which this profile takes part."""
        group, member = self._groups.get(group_id), self._groups.member(group_id, address)
        is_open = group is not None and group.state is GroupState.ACTIVE
        return is_open and member is not None and member.state is MemberState.ACTIVE

    def has_to_do_with(self, group_id: str, address: str) -> bool:
        """True for the owner and for all present and former members of a known group."""
        group = self._groups.get(group_id)
        return group is not None and (
            group.owner_address == address or self._groups.member(group_id, address) is not None
        )

    def free_places(self, group_id: str | None = None) -> int:
        """How many users can still be invited to a group, or to a new one."""
        limit = max(2, min(self._max_members(), MAX_MEMBERS))
        if group_id is None:
            return limit - 1
        used = self._groups.members(group_id, MemberState.ACTIVE, MemberState.INVITED)
        return max(0, limit - len(used))

    # --- Decisions of the owner -------------------------------------------------------------------

    def create(self, name: str, addresses: Iterable[str]) -> Group:
        """Create a group and invite contacts. Nobody is a member before they have accepted."""
        name = validate_name(name)
        invited = self._require_contacts(addresses)
        if len(invited) > self.free_places():
            raise ValidationError(f"A group can have up to {self.free_places() + 1} members.")
        now = self._clock()
        group = Group(
            id=new_id(),
            name=name,
            owner_address=self._own_address,
            state=GroupState.ACTIVE,
            revision=1,
            latest_revision=1,
            invitation_id=None,
            member_count=1,
            created_at=now,
            updated_at=now,
        )
        owner = GroupMember(
            group_id=group.id,
            address=self._own_address,
            display_name=self._own_name(),
            role=MemberRole.OWNER,
            state=MemberState.ACTIVE,
            invitation_id=None,
            added_revision=1,
        )
        with self._db.transaction():
            self._groups.save(group)
            self._groups.save_member(owner, now)
            for address in invited:
                self._invite(group, address)
        self._changed(group.id)
        return group

    def invite(self, group_id: str, addresses: Iterable[str]) -> None:
        invited = self._require_contacts(addresses)
        with self._db.transaction():
            group = self._require_owned(group_id)
            invited = [address for address in invited if self._can_be_invited(group_id, address)]
            if len(invited) > self.free_places(group_id):
                raise ValidationError("There are not enough free places in this group.")
            for address in invited:
                self._invite(group, address)
        self._changed(group_id)

    def can_be_invited(self, group_id: str) -> list[str]:
        """Addresses of contacts who are neither members nor invited."""
        return [
            contact.lxmf_address
            for contact in self._contacts.accepted()
            if self._can_be_invited(group_id, contact.lxmf_address)
        ]

    def rename(self, group_id: str, name: str) -> None:
        name = validate_name(name)
        with self._db.transaction():
            group = self._require_owned(group_id)
            if group.name == name:
                return
            self._new_revision(replace(group, name=name), Change.RENAMED)
        self._changed(group_id)

    def remove_member(self, group_id: str, address: str) -> None:
        """Remove a member, or withdraw an invitation.

        Members who are offline learn it later. Until then they still send messages to the
        removed user. Messages that were already delivered cannot be taken back.
        """
        with self._db.transaction():
            group = self._require_owned(group_id)
            member = self._groups.member(group_id, address)
            if member is None or member.role is MemberRole.OWNER:
                return
            if member.state is MemberState.ACTIVE:
                self._end_membership(group, member, MemberState.REMOVED)
            elif member.state is MemberState.INVITED:
                self._set_state(member, MemberState.REMOVED)
                self._dismiss(group, member)
            else:  # An invitation that has already ended only disappears from the list.
                self._set_state(member, MemberState.REMOVED)
        self._changed(group_id)

    def close(self, group_id: str) -> None:
        """End the group for everybody. This is final."""
        with self._db.transaction():
            group = self._require_owned(group_id)
            revision = group.revision + 1
            others = self._groups.members(group_id, MemberState.ACTIVE, MemberState.INVITED)
            for member in others:
                if member.address != self._own_address:
                    self._send(member.address, GroupClosed(group_id, revision))
                if member.state is MemberState.INVITED:
                    self._set_state(member, MemberState.REMOVED)
            self._save(group, state=GroupState.CLOSED, revision=revision, latest_revision=revision)
        self._changed(group_id)

    # --- Decisions of an invited user or member ---------------------------------------------------

    def accept(self, group_id: str) -> None:
        """Join. This tells the own address and name to all present and future members."""
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None or group.state is not GroupState.INVITED or not group.invitation_id:
                raise ValidationError("This invitation is no longer valid.")
            self._send(
                group.owner_address, GroupAccept(group_id, group.invitation_id, self._own_name())
            )
            self._save(group, state=GroupState.JOINING)
        self._changed(group_id)

    def decline(self, group_id: str) -> None:
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None or group.state is not GroupState.INVITED:
                return
            if group.invitation_id:
                self._send(group.owner_address, GroupDecline(group_id, group.invitation_id))
            self._drop_invitation(group)
        self._changed(group_id)

    def leave(self, group_id: str) -> None:
        """Works at once and without a connection. The others are told as soon as possible."""
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None or self.is_owner(group):
                raise ValidationError("The owner cannot leave a group, but close it.")
            if group.state is GroupState.JOINING:
                # The owner may have added this profile already. The invitation tells which
                # membership is meant.
                assert group.invitation_id is not None
                self._send(group.owner_address, GroupDecline(group_id, group.invitation_id))
            elif group.state is GroupState.ACTIVE:
                for member in self.members(group_id):
                    if member.address != self._own_address:
                        self._send(member.address, GroupLeave(group_id, group.revision))
            else:
                return
            self._end(group, GroupState.LEFT)
        self._changed(group_id)
        self.on_membership(group_id)

    def forget(self, group_id: str) -> None:
        """Delete a group that has ended, with all its messages, from this computer."""
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None:
                return
            if group.state not in _ENDED:
                raise ValidationError("Leave or close the group first.")
            self._messages.delete_conversation(group.conversation)
            self._groups.delete(group_id)
        self._changed(group_id)

    # --- Events for the owner ---------------------------------------------------------------------

    def handle_accept(self, source: str, event: GroupAccept) -> None:
        with self._db.transaction():
            group, member = self._own_group(event.group_id), self._member(event.group_id, source)
            if group is None or member is None:
                return
            is_valid = (
                group.state is GroupState.ACTIVE
                and member.state is MemberState.INVITED
                and member.invitation_id == event.invitation_id
            )
            if not is_valid:
                self._answer(group, member)
                return
            joined = replace(
                member,
                display_name=event.display_name,
                state=MemberState.ACTIVE,
                added_revision=group.revision + 1,
            )
            self._groups.save_member(joined, self._clock())
            self._new_revision(group, Change.ADDED)
        self._changed(event.group_id)

    def handle_decline(self, source: str, event: GroupDecline) -> None:
        with self._db.transaction():
            group, member = self._own_group(event.group_id), self._member(event.group_id, source)
            if group is None or member is None or member.invitation_id != event.invitation_id:
                return
            if member.state in (MemberState.INVITED, MemberState.EXPIRED):
                self._set_state(member, MemberState.DECLINED)
            elif member.state is MemberState.ACTIVE and group.state is GroupState.ACTIVE:
                # The user has changed their mind before the confirmation arrived.
                self._end_membership(group, member, MemberState.LEFT)
        self._changed(event.group_id)

    def handle_state_request(self, source: str, event: GroupStateRequest) -> None:
        with self._db.transaction():
            group, member = self._own_group(event.group_id), self._member(event.group_id, source)
            if group is not None and member is not None:
                self._answer(group, member)

    def _answer(self, group: Group, member: GroupMember) -> None:
        """Tell a user how things stand. Who never had to do with the group gets no answer."""
        now = self._clock()
        delay = max(0.0, self._next_answer.get(member.address, 0.0) - now)
        self._next_answer[member.address] = now + delay + ANSWER_INTERVAL_SECONDS
        if group.state is GroupState.CLOSED:
            self._send(member.address, GroupClosed(group.id, group.revision), delay)
        elif member.state is MemberState.ACTIVE:
            self._send(member.address, self._snapshot(group, Change.UPDATE), delay)
        elif member.state is MemberState.INVITED:
            self._send(member.address, self._invitation(group, member), delay)
        else:
            self._dismiss(group, member, delay)

    # --- Events for members -----------------------------------------------------------------------

    def handle_invite(self, source: str, event: GroupInvite) -> None:
        if not self._may_invite(source):
            log.info("Ignored an invitation because of the privacy settings")
            return
        now = self._clock()
        with self._db.transaction():
            group = self._groups.get(event.group_id)
            if group is None:
                if len(self._groups.with_state(GroupState.INVITED)) >= MAX_INVITATIONS:
                    log.warning("Discarded an invitation: there are too many")
                    return
                group = Group(
                    id=event.group_id,
                    name=event.name,
                    owner_address=source,
                    state=GroupState.INVITED,
                    revision=0,
                    latest_revision=0,
                    invitation_id=event.invitation_id,
                    member_count=event.member_count,
                    created_at=now,
                    updated_at=now,
                )
            elif (
                group.owner_address != source
                or group.state is GroupState.CLOSED
                or group.invitation_id == event.invitation_id
            ):
                return
            else:
                # The owner invites again. An earlier membership has ended, even if the message
                # about that is still on its way.
                group = replace(
                    group,
                    name=event.name,
                    state=GroupState.INVITED,
                    invitation_id=event.invitation_id,
                    member_count=event.member_count,
                    updated_at=now,
                )
            self._groups.save(group)
        self._changed(event.group_id)

    def handle_snapshot(self, source: str, event: GroupSnapshot) -> None:
        with self._db.transaction():
            group = self._from_owner(source, event.group_id)
            if group is None or not self._is_acceptable(group, event):
                return
            now = self._clock()
            # An answer to a question is the newest state. Claims of members do not count more.
            is_answer = event.change is Change.UPDATE
            latest = event.revision if is_answer else max(group.latest_revision, event.revision)
            if event.revision > group.revision or group.state is GroupState.JOINING:
                self._apply(group, event, now)
            self._save(
                self._require(event.group_id),
                state=GroupState.ACTIVE,
                revision=event.revision,
                latest_revision=latest,
            )
        self._changed(event.group_id)
        self.on_membership(event.group_id)
        current = self._groups.get(event.group_id)
        if current is not None and current.is_uncertain:
            self.request_state(event.group_id)

    def _is_acceptable(self, group: Group, event: GroupSnapshot) -> bool:
        own = next((m for m in event.members if m.address == self._own_address), None)
        if own is None or event.members[0].address != group.owner_address:
            log.warning("Ignored a list of members that is not valid for this profile")
            return False
        if group.state is GroupState.JOINING:
            # After leaving and joining again, a list from the time before does not count.
            return own.added_revision > group.revision
        if group.state is not GroupState.ACTIVE or event.revision < group.revision:
            log.info("Ignored an outdated list of members")
            return False
        return True

    def _apply(self, group: Group, event: GroupSnapshot, now: float) -> None:
        known = {member.address: member for member in self._groups.members(group.id)}
        listed = set()
        for entry in event.members:
            listed.add(entry.address)
            previous = known.get(entry.address)
            has_left = (
                previous is not None
                and previous.state is MemberState.LEFT
                and previous.added_revision == entry.added_revision
            )
            is_owner = entry.address == group.owner_address
            self._groups.save_member(
                GroupMember(
                    group_id=group.id,
                    address=entry.address,
                    display_name=entry.display_name,
                    role=MemberRole.OWNER if is_owner else MemberRole.MEMBER,
                    # The owner does not know yet that this member has left.
                    state=MemberState.LEFT if has_left else MemberState.ACTIVE,
                    invitation_id=None,
                    added_revision=entry.added_revision,
                ),
                now,
            )
        for member in known.values():
            if member.address not in listed and member.state is MemberState.ACTIVE:
                self._set_state(member, MemberState.REMOVED)
        self._groups.save(replace(group, name=event.name))

    def handle_dismissal(self, source: str, event: GroupDismissal) -> None:
        with self._db.transaction():
            group = self._from_owner(source, event.group_id)
            # The invitation tells which membership is meant. A later one is not affected.
            if group is None or group.invitation_id != event.invitation_id:
                return
            if group.state is GroupState.INVITED:
                self._drop_invitation(group)
            elif group.state in (GroupState.JOINING, GroupState.ACTIVE):
                revision = max(group.revision, event.revision)
                self._end(replace(group, revision=revision), GroupState.REMOVED)
            else:
                return
        self._changed(event.group_id)
        self.on_membership(event.group_id)

    def handle_closed(self, source: str, event: GroupClosed) -> None:
        with self._db.transaction():
            group = self._from_owner(source, event.group_id)
            if group is None or group.state in _ENDED:
                return
            if group.state is GroupState.INVITED:
                self._drop_invitation(group)
            else:
                revision = max(group.revision, event.revision)
                self._end(replace(group, revision=revision), GroupState.CLOSED)
        self._changed(event.group_id)
        self.on_membership(event.group_id)

    def handle_leave(self, source: str, event: GroupLeave) -> None:
        """For the owner and for all other members. Everybody can only leave themselves."""
        with self._db.transaction():
            group = self._groups.get(event.group_id)
            member = self._member(event.group_id, source)
            if (
                group is None
                or group.state is not GroupState.ACTIVE
                or member is None
                or member.state is not MemberState.ACTIVE
                or member.role is MemberRole.OWNER
                or (member.added_revision or 0) > event.revision  # An earlier membership.
            ):
                return
            if self.is_owner(group):
                self._end_membership(group, member, MemberState.LEFT)
            else:
                # Do not send anything to them from now on. The new list comes from the owner.
                self._set_state(member, MemberState.LEFT)
                self._save(group)
        self._changed(event.group_id)

    # --- Uncertain membership ---------------------------------------------------------------------

    def heard_of(self, group_id: str, revision: int) -> None:
        """A member has mentioned a newer list. Until it arrives, nothing is sent."""
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None or self.is_owner(group) or revision <= group.latest_revision:
                return
            self._save(group, latest_revision=revision)
        self._changed(group_id)

    def request_state(self, group_id: str) -> None:
        """Ask the owner for the current list."""
        group, now = self._groups.get(group_id), self._clock()
        if group is None or self.is_owner(group):
            return
        if now - self._requested_at.get(group_id, -REQUEST_INTERVAL_SECONDS) < (
            REQUEST_INTERVAL_SECONDS
        ):
            return
        self._requested_at[group_id] = now
        self._outbox.add(
            group.owner_address,
            GROUPS,
            GroupStateRequest(group_id, group.revision),
            lifetime=REQUEST_LIFETIME_SECONDS,
            topic=f"group-state:{group_id}",
            replace=True,
        )
        self._outbox.wake()

    # --- Results of own events --------------------------------------------------------------------

    def _on_result(self, recipient: str, event: ProtocolEvent, result: Result) -> None:
        """Called on the thread of the outbound worker or of the outbox."""
        if result is Result.DELIVERED:
            if isinstance(event, GroupInvite):
                self._publish(GroupChanged(event.group_id))
            return
        with self._db.transaction():
            if isinstance(event, GroupInvite):
                member = self._member(event.group_id, recipient)
                if member is None or member.state is not MemberState.INVITED:
                    return
                if member.invitation_id != event.invitation_id:
                    return
                unsupported = result is Result.UNSUPPORTED
                self._set_state(
                    member, MemberState.UNSUPPORTED if unsupported else MemberState.EXPIRED
                )
            elif isinstance(event, GroupAccept):
                group = self._groups.get(event.group_id)
                if group is None or group.state is not GroupState.JOINING:
                    return
                if group.invitation_id != event.invitation_id:
                    return
                self._save(group, state=GroupState.INVITED)  # The user can try it again.
            else:
                return
        self._changed(event.group_id)

    # --- Helpers ----------------------------------------------------------------------------------

    def _require_contacts(self, addresses: Iterable[str]) -> list[str]:
        """Remove repetitions, and refuse everybody who is not a contact of this profile."""
        chosen = list(dict.fromkeys(addresses))
        if not chosen:
            raise ValidationError("Select at least one contact.")
        for address in chosen:
            if address == self._own_address or not self._contacts.is_accepted(address):
                raise ValidationError("Only contacts of this network profile can be invited.")
        return chosen

    def _can_be_invited(self, group_id: str, address: str) -> bool:
        member = self._groups.member(group_id, address)
        return member is None or member.state not in (MemberState.ACTIVE, MemberState.INVITED)

    def _require(self, group_id: str) -> Group:
        group = self._groups.get(group_id)
        if group is None:
            raise ValidationError("This group no longer exists.")
        return group

    def _require_owned(self, group_id: str) -> Group:
        group = self._require(group_id)
        if not self.is_owner(group) or group.state is not GroupState.ACTIVE:
            raise ValidationError("Only the owner can change an open group.")
        return group

    def _own_group(self, group_id: str) -> Group | None:
        group = self._groups.get(group_id)
        return group if group is not None and self.is_owner(group) else None

    def _from_owner(self, source: str, group_id: str) -> Group | None:
        """The group, but only if the verified sender is its owner and not this profile."""
        group = self._groups.get(group_id)
        if group is None or group.owner_address != source or self.is_owner(group):
            log.info("Ignored a group event that is not from the owner of a known group")
            return None
        return group

    def _member(self, group_id: str, address: str) -> GroupMember | None:
        return self._groups.member(group_id, address)

    def _set_state(self, member: GroupMember, state: MemberState) -> None:
        self._groups.save_member(replace(member, state=state), self._clock())

    def _save(self, group: Group, **changes: object) -> None:
        """Store the group. The number of members always belongs to the current list."""
        group = replace(group, updated_at=self._clock(), **changes)
        if group.state is GroupState.ACTIVE:
            group = replace(group, member_count=len(self.members(group.id)))
        self._groups.save(group)

    def _end(self, group: Group, state: GroupState) -> None:
        """The own membership is over. The history and the names of the members stay."""
        self._outbox.discard_topic(group.owner_address, f"group-state:{group.id}")
        self._save(group, state=state, latest_revision=group.revision)

    def _drop_invitation(self, group: Group) -> None:
        """Without earlier messages, nothing remains of an invitation that was not accepted."""
        if self._messages.page(group.conversation, 1):
            self._save(group, state=GroupState.LEFT)
        else:
            self._groups.delete(group.id)

    def _invite(self, group: Group, address: str) -> None:
        contact = self._contacts.get(address)
        assert contact is not None
        member = GroupMember(
            group_id=group.id,
            address=address,
            display_name=contact.display_name,
            role=MemberRole.MEMBER,
            state=MemberState.INVITED,
            invitation_id=new_id(),
            added_revision=None,
        )
        self._groups.save_member(member, self._clock())
        self._send(address, self._invitation(group, member))

    def _invitation(self, group: Group, member: GroupMember) -> GroupInvite:
        assert member.invitation_id is not None
        count = len(self.members(group.id))
        return GroupInvite(group.id, member.invitation_id, group.name, count)

    def _end_membership(self, group: Group, member: GroupMember, state: MemberState) -> None:
        self._set_state(member, state)
        self._new_revision(group, Change.REMOVED)
        if state is MemberState.REMOVED:
            self._dismiss(replace(group, revision=group.revision + 1), member)

    def _dismiss(self, group: Group, member: GroupMember, delay: float = 0.0) -> None:
        if member.invitation_id is not None:
            event = GroupDismissal(group.id, group.revision, member.invitation_id)
            self._send(member.address, event, delay)

    def _new_revision(self, group: Group, change: Change) -> None:
        """Store the next revision of an own group and tell all members."""
        revision = group.revision + 1
        self._save(group, revision=revision, latest_revision=revision)
        snapshot = self._snapshot(self._require(group.id), change)
        for member in snapshot.members:
            if member.address != self._own_address:
                self._send(member.address, snapshot)

    def _snapshot(self, group: Group, change: Change) -> GroupSnapshot:
        """The owner comes first in the list. Pending invitations are not part of it."""
        members = tuple(
            Member(member.address, member.display_name, member.added_revision or 1)
            for member in self.members(group.id)
        )
        return GroupSnapshot(change, group.id, group.revision, group.name, members)

    def _send(self, address: str, event: ProtocolEvent, delay: float = 0.0) -> None:
        """Each event contains everything that matters, so it replaces an older one."""
        self._outbox.add(
            address,
            GROUPS,
            event,
            lifetime=EVENT_LIFETIME_SECONDS,
            delay=delay,
            topic=_topic(event.group_id),
            replace=True,
        )

    def _changed(self, group_id: str) -> None:
        self._outbox.wake()
        self._publish(GroupChanged(group_id))
        self._publish(ConversationsChanged())


def _topic(group_id: str) -> str:
    return f"group:{group_id}"

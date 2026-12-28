"""Everything that this device knows about one message."""

from collections.abc import Callable, Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from hermit.models.message import Message, MessageRecipient
from hermit.ui import icons, strings
from hermit.ui.components.forms import caption
from hermit.ui.components.quote import content_of
from hermit.ui.components.widgets import label, push_button
from hermit.ui.dialogs import BaseDialog
from hermit.ui.formatting import date_and_time
from hermit.ui.group_dialogs import People
from hermit.ui.message_status import status_of, status_of_recipient


class MessageDialog(BaseDialog):
    """The details of a message, and for an own group message the state of every recipient."""

    retry_requested = Signal(object)

    def __init__(
        self,
        parent: QWidget | None,
        message: Message,
        author: str,
        recipients_of: Callable[[int], Sequence[MessageRecipient]] = lambda _id: (),
    ) -> None:
        """``author`` is empty for a message of the user."""
        super().__init__(parent, strings.MESSAGE_DETAILS, 440)
        self._author = author
        self._recipients_of = recipients_of
        self.message = message
        self.summary = label(role="secondary", wrap=True)
        self.body.addWidget(self.summary)
        self.message_id = label(message.shared_id or "", "mono", wrap=True, selectable=True)
        if message.shared_id is not None:
            self.body.addSpacing(6)
            self.body.addWidget(caption(strings.MESSAGE_ID))
            # A place at which the long number can be broken.
            half = len(message.shared_id) // 2
            shown = message.shared_id
            self.message_id.setText(f"{shown[:half]}\n{shown[half:]}" if half > 16 else shown)
            self.message_id.setAccessibleName(strings.MESSAGE_ID)
            self.body.addWidget(self.message_id)
        self.recipients = People(strings.RECIPIENTS, selectable=False)
        self.note = label(strings.MISSING_RECEIPT_NOTE, "small", wrap=True)
        self.retry_button = push_button(strings.RETRY_FAILED)
        self.retry_button.clicked.connect(lambda: self.retry_requested.emit(self.message))
        self.done_button = push_button(strings.DONE, "primary")
        self.done_button.clicked.connect(self.accept)
        self.body.addSpacing(6)
        self.body.addWidget(self.recipients)
        self.body.addSpacing(4)
        self.body.addWidget(self.note)
        self.recipients.setVisible(message.progress is not None)
        self.note.setVisible(message.progress is not None)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addStretch(1)
        bottom.addWidget(self.retry_button)
        bottom.addWidget(self.done_button)
        self.body.addSpacing(12)
        self.body.addLayout(bottom)
        self.done_button.setFocus()
        self.update_message(message)

    def update_message(self, message: Message) -> None:
        self.message = message
        self.summary.setText("\n".join(self._facts(message)))
        self.recipients.clear()
        for recipient in self._recipients_of(message.id):
            status = status_of_recipient(recipient)
            item = self.recipients.add(recipient.display_name, status.text, recipient.address)
            item.setIcon(icons.icon(status.icon, 16, status.tint))
            item.setToolTip(status.tooltip)
        self.recipients.fit()
        delivery = message.delivery_status
        self.retry_button.setVisible(delivery is not None and delivery.can_retry)
        if self.isVisible():
            self.fit_height()

    def _facts(self, message: Message) -> list[str]:
        facts = [strings.WRITTEN_BY.format(name=self._author or strings.QUOTE_OF_YOU)]
        # The clock of the author. It can be wrong.
        facts.append(strings.WRITTEN_AT.format(time=date_and_time(message.created_at)))
        if message.received_at is not None:
            facts.append(strings.RECEIVED_AT.format(time=date_and_time(message.received_at)))
        status = status_of(message)
        if message.progress is not None:
            facts.append(strings.progress_text(message.progress))
        elif status is not None:
            facts.append(strings.STATUS_OF_MESSAGE.format(status=status.text))
        if message.reply is not None:
            original = message.reply.original
            text = strings.ORIGINAL_UNAVAILABLE if original is None else content_of(original)
            facts.append(strings.REPLY_TO_MESSAGE.format(text=text))
        return facts

"""HermitUpdater.exe: installs a version that Hermit has downloaded.

It is a program of its own, because Windows does not replace files that are in use. It never opens
a connection. It does not trust Hermit either, but verifies the signed package again.
"""

#: Raise it if a release needs something from the helper that older ones cannot do.
UPDATER_VERSION = "1.0.0"
#: The oldest helper that can install this version of Hermit. It becomes a part of the signature.
NEEDS_UPDATER = "1.0.0"

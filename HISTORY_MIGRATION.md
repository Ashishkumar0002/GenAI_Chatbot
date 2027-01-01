# Offline saved-history encryption migration

This is an operator-run copy-only tool, not automatic migration or key rotation.
It imports neither application configuration nor dotenv. Use it **only after
the database owner has approved migration**. No actual database has been run
through this tool during development.

1. Stop all app processes. Create a separate restricted backup and verify it.
   Ensure the source is an offline clean SQLite database (no WAL, SHM or journal
   sidecars). The tool refuses sidecars rather than modifying or checkpointing
   them. If sidecars exist, obtain a safe offline snapshot under owner approval.
2. Install the repository requirements in a local virtual environment. Generate
   or retrieve the privately stored **existing** AES-256 history key if the DB
   already has encrypted chats. For an entirely plaintext source, use a newly
   generated random 32-byte key as described in the README. Never paste a key
   into a command argument, chat, code, screenshot, or version control.
3. Choose a **new** output filename in an existing private directory with
   owner-only filesystem access. Run from the project root:

   ```sh
   python migrate_history.py /private/source.db /private/encrypted-copy.db --confirm-offline
   ```

   Enter/confirm the key privately at the hidden terminal prompt. If the
   terminal cannot hide input, the migration refuses to run.
4. The tool opens source in SQLite read-only immutable mode, refuses known
   nonempty unowned legacy tables and unknown schemas/columns, validates source
   integrity and key, creates a fresh database (not a copied SQLite page file),
   preserves existing account IDs/password hashes, owner IDs, chat/message IDs,
   roles, retention and AUTOINCREMENT high-water marks. It encrypts all titles,
   message bodies and source JSON before inserting them; validates logical
   counts and authenticated round-trip content in a single destination
   transaction; verifies the source SHA-256 again; then publishes the complete
   output through a same-filesystem hard link which cannot replace an existing
   filename. Filesystems without hard-link support fail closed. Source and its
   backup are never removed, rewritten, or silently switched.
5. Verify a **separate test instance** against the new copy, with the same key,
   correct accounts and expected history. Only after the owner approves the
   switch should the app's DB path change. Actual cleanup, backup retention,
   old file removal, unowned-chat owner assignment and key rotation are separate
   tasks and are **not** included.

If an earlier app's unowned tables contain records, the tool refuses the whole
conversion: ownership cannot be guessed. No source content, key, account names,
hashes or paths are printed in successful output; only record counts. On a
failure it prints a generic message. The temporary destination is restricted
on POSIX (0600); Windows must use a private ACL-controlled folder. A filesystem
or unexpected power failure can leave a private temporary file; treat it as
sensitive and review it separately. Do not run against an active DB. This is
application-level encryption, not full-disk encryption: metadata and original
plaintext source/backups/storage remnants remain sensitive.

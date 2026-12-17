# Recovery fault qualification (ST-002)

These tests qualify local process interruption and bounded disk-full faults on Linux. They don't simulate a power cut, storage firmware failure, or concurrent modification of Studio-owned directories by another process outside Studio.

Reproduce with Python from the Studio checkout:

```sh
python3 -m unittest discover -s tests -p test_recovery_faultmatrix.py -v
python3 -m unittest discover -s tests -p test_project_init_faults.py -v
```

| Write boundary | Injected fault | Required observation |
| --- | --- | --- |
| Fresh project initialization | Process exit before schema staging, after identity link, before and after the database link, or after parent directory sync | Before the database link, the reserved directory cannot open as a project. Afterwards, the published revision-0 SQLite DB, WAL mode, and identity agree. Retrying never overwrites the reserved or complete folder. |
| Fresh project initialization | Real SQLite FULL during schema creation, or injected ENOSPC at root/staging/asset directory creation, marker/DB sync, marker/DB link, or directory sync | Before a successful publication, only owned paths are rolled back; unrelated files and pre-existing targets survive. Fresh-name retries and normal opening/editing still work. |
| Live SQLite edit | Process exit before COMMIT or after COMMIT but before automatic backup | Old or new committed revision opens respectively; independent SQLite integrity check and RGB frame match; media unchanged. |
| Live SQLite page allocation | Real SQLITE_FULL from a file-backed SQLite page limit after a prior row update | Entire edit transaction rolls back; previous revision persists and original SQLite error code remains visible. |
| Manual checkpoint | Process exit before durable link or after durable link | Before: no checkpoint at final path. After: standalone SQLite checkpoint integrity and original revision pass. Existing copies unchanged; occupied destination never replaced. |
| Manual checkpoint | Injected ENOSPC at file sync, file link or directory sync | No reported or visible completed new checkpoint; prior copy and committed revision survive. |
| Automatic checkpoint | Process exit during inner copy, before final checkpoint link, or after durable link before prune | Previous copies retained; at most one extra snapshot; next successful pass prunes to three and reaps recognised staged files. Unknown nested content stays untouched. |
| Automatic rotation | Injected ENOSPC while pruning | Edits commit; do not stack additional backups on top of a failed trim. Retry repairs retention and captures latest revision. |
| V1→V2 copy upgrade | Process exit before or after staged schema transaction | Original V1 bytes intact; incomplete destination is not openable and cannot be overwritten; a fresh destination upgrades successfully. |
| Recovery copy | Process exit before/after moving verified assets and before/after final DB link | Before DB publication incomplete candidate is detected; after public DB link the exact revision and frame open. Original bytes and same-name no-overwrite persist; a new name can recover again. |
| Upgrade and recovery file staging | Injected ENOSPC at destination mkdir, copying, identity marker, moving media, DB publication, or directory sync | No candidate is left visible after caught failure; original bytes unchanged. |

## If an interrupted copy remains

- Studio automatically cleans only recognised names inside its locked **automatic** staging folder. It deliberately won't delete unfamiliar content.
- A hidden `.studio-backup-*` or `.studio-upgrade-*` folder may survive a hard interruption outside automatic staging. It isn't a finished checkpoint or a project. No command claims it succeeded without publication.
- If a recovery or upgrade destination already exists after the process stops, open it only if it has `project.sqlite3` and passes normal Studio checks. If there's no database, don't treat it as recovered. Use a new destination name in the CLI, or move the confirmed-incomplete destination aside before retrying the fixed-name browser workflow. Studio doesn't delete or overwrite that folder on a retry.
- A hard-stop after publication can leave a valid copy without a successful response. Verify that copy first rather than attempting to overwrite it. Keep the original media and V2 `project.id`.

Not covered: power-cut/storage qualification, kernel filesystem fault injection for every syscall, and native non-Linux behavior. An injected ENOSPC is different from hardware media failure; SQLite page exhaustion is the real SQLite error case here.

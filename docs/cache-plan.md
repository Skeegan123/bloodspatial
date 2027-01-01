# Preview cache cleanup

In Studio, open [Projects → Storage…](../apps/studio/README.md#check-storage-before-a-run)
to inspect a walk, set storage limits or review cleanup. The walk view
includes prepared images beside the project. Both Studio and the CLI
restrict removal to eligible cache names inside the selected project.

## Preview with the CLI

Close Studio and finish writes to the project. For each walk, pass the
directory containing `project.json` to the native CLI.

~~~sh
bin/bsfm spatial clear-cache "$walk/project" --plan
~~~

The preview reads the index and scans file metadata within this project.
It creates no lock file or cache directory and makes no changes. Files
outside the project, including referenced recordings and prepared images,
are outside the totals. The preview refuses symbolic links, special files,
invalid indexes and detected changes during the scan. It does not verify
individual revisions or lock out concurrent writers. Run it again if the
project changes.

For example, two eligible names for the same 100-byte file and a third
eligible 40-byte file also linked outside the cache could give this report.

~~~json
{
  "eligible_files": 3,
  "eligible_logical_bytes": 240,
  "retained_files": 12,
  "retained_logical_bytes": 8320,
  "cache_only_logical_bytes": 100,
  "shared_files": 1,
  "unknown_link_files": 0,
  "free_space_gain_known": false
}
~~~

- **Eligible** counts regular files directly in `cache/` named with a
  lowercase 64-digit hexadecimal key and `.bin` or `.sec`. Empty files count.
- **Retained** counts every other regular file under the project, including
  records, masks, local media, unrelated files and nested cache contents.
  Both totals sum file lengths once per name, including hard links.
- **Cache only** counts a file’s length once when every hard link is
  eligible. `shared_files` counts eligible names with links that survive
  cleanup. `unknown_link_files` counts eligible names without enough link
  information. Neither contributes to the cache-only total.
- **Free space gain** is always unknown. Open files, sparse allocation,
  compression and shared storage can change the space actually released.

To remove the eligible files, run `bin/bsfm spatial clear-cache "$walk/project"`
without `--plan`. This takes the normal project lock and evaluates the
current cache again. Later solves may need to recompute cached work.

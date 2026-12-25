# Offline viewer

This library runs inside a page written by [bpack](../pack/README.md). It exposes the shared viewport and inspection packages through a small C interface for WebAssembly. It holds the cloud and owns the orbit, filters, picking, observation lookup and PLY export. The page passes in pointer positions and draws labels, photos and tables.

See `src/viewer.blood` for the interface and `src/scene.blood` for the packed record. Change `MAGIC` in both packages with the record layout. A viewer rejects a page from another version.

[`tools/build_pack.sh`](../pack/README.md#build) also builds this library.

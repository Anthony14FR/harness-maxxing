# Harness Link modules: the catalog

Optional packs a paired computer installs with the `module` tool of Claude (e.g. a renderer). Each module is one card,
`<id>.json`, in this folder. The server reads the cards here, then those of the workspace (`<workspace>/link-modules/`):
a workspace card with the same id replaces the one shipped here. Any file of this folder that is not `<id>.json`
(this README) is ignored.

## A card

```json
{
  "id": "demo",
  "name": "Demo",
  "version": "1.0",
  "description": "What it adds to the computer",
  "size_mb": 12,
  "platforms": ["darwin/arm64"],
  "files": [
    {"name": "demo-1.0.tar.gz", "size": 12345678, "sha256": "<64 hex digits>",
     "url": "https://github.com/<owner>/<repo>/releases/download/demo-1.0/demo-1.0.tar.gz"}
  ],
  "steps": [
    {"op": "unpack", "file": "demo-1.0.tar.gz", "to": "."},
    {"op": "chmod", "path": "bin/demo", "mode": "755"},
    {"op": "symlink", "target": "bin/demo", "link": "~/harness-demo"}
  ],
  "verify": ["bin/demo", "--version"],
  "commands": {"demo": "bin/demo"},
  "caps": ["demo.run"],
  "skills": []
}
```

- `files`: every file (a bare name, not starting with `.`) with its exact `size` and `sha256`. `url` (https only) is optional: the server downloads the file
  on the first install, checks its size and SHA-256, and keeps it in `<state>/devices/modules/<id>/<version>/<name>`.
  At most 2 GiB per file.
- `steps`: only `unpack`, `chmod`, `symlink` (inside the module folder, or `~/harness-<name>`) and `write_file`.
- `verify`: a file of the module (`./name` or `dir/name`) and its arguments, run without a shell.
- `caps`: what the module adds, reported by the device; `skills`: workspace skills shown to Claude as a suggestion.

## Add a module

- To the catalog (for everyone): publish the files as release assets, add the card with their `url` here.
- On one server only: `maxxing devices modules add demo.json demo-1.0.tar.gz` copies the card into
  `<workspace>/link-modules/` and the files into the server's cache (checked against the card). A file the card gives a
  `url` for may be left out. `maxxing devices modules list` shows every module and where its files are.

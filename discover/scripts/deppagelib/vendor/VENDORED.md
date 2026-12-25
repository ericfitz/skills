# Vendored libraries

`dependency_report.py` puts these into the page it writes, with the three license texts, so the report
opens from disk with no requests. All are MIT.

| File | Package and version | Source | SHA-256 |
|---|---|---|---|
| `cytoscape.min.js` | cytoscape 3.35.1 | npm `cytoscape@3.35.1`, `dist/cytoscape.min.js` | `01f8eb13651e2ab576d59b3757006707a916e460828707de37a34b40b7a0ff06` |
| `cytoscape-dagre.min.js` | cytoscape-dagre 4.1.0, dagre built in | npm `cytoscape-dagre@4.1.0`, `dist/cytoscape-dagre.min.js` | `001b3542c717f2084177aa58b73879986c2d2406017fa63968980677c056f279` |

Licenses: `LICENSE-cytoscape` and `LICENSE-cytoscape-dagre` from the two packages above;
`LICENSE-dagre` from npm `@dagrejs/dagre@3.1.5`, which covers the dagre code inside cytoscape-dagre.

## Updating

1. `npm pack <package>@<version>` in an empty directory and unpack it. Run nothing from it.
2. Copy the `.min.js` file and the license here, unchanged.
3. Update the versions and `shasum -a 256` values above.
4. Run `uv run pytest -q tests/test_dependency_report.py` on a machine with Chrome.

`shortcut:` updated by hand. Upgrade when one has a security advisory that affects a local file.

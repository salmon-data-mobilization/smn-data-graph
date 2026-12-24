# See and search a graph view

`python -m cohort.visualizer VIEW.nq [MORE.nq ...]` serves a read-only page on this computer. It needs `pyoxigraph` only. Open the address that it prints. The files can be a [release view](release-rdf-view.md) and [computed-result statements](computed-result.md). Do not open the views of two releases together: read them one at a time.

A view that was written with another `SALMONGRAPH_BASE` needs the same variable here.

The first start builds a cache in `~/.cache/smn-graph-visualizer` (`--cache` changes the folder). Later starts of the same files use it again. The cache holds the values, and only its owner can read it. Delete the folder to remove it.

## Read the page

Every drawing has the same columns. From left to right: who published it, the source, the source cell, the row, what the row describes, and its status and cautions.

1. **Overview.** One card for each kind of node, with its count.
2. **Rows.** Open a population, a source, a hold or any other shared node to see its rows. Each card that you open adds a filter.
3. **One node.** Open a row or a computed result to see its evidence chain, with its holds, rights and pending assertions. "Links" lists every link of the node in both directions.

Search covers names, identifiers and shown texts, and finds a node by its full IRI. With the keyboard: `/` searches, arrow keys move between cards, `Enter` opens a card, `+`, `-` and `0` zoom and fit. The side panel holds the same content as text.

## Hidden values

"Show values" is off at each start and after each reload. While it is off, the server does not send a measured value or the text of a computed result, and a search never looks in them. For each kind of node, a short list in [index.py](../cohort/visualizer/index.py) names the texts that the server may send: for example a source's identifier, a row's years, or the description of a right. Every other literal is hidden, also in labels, lists and filters. A row or a computed result keeps this protection when it has other types or an unusual identifier.

A publisher's flag, a ruling or a rights text can quote a number. These are shown.

## Limits

- The server listens on `127.0.0.1` only, and the page makes no other request. It answers `/api/` addresses only to its own page, so typing one in the browser gives an error. A program can imitate the page: the server has no password, so another account on this computer can ask it for values while it runs.
- An evidence chain lists every caution, and draws at most 150 other nodes. The page says when it leaves nodes out. Lists load 50 items at a time.
- A chain stops at another row, for example one that this row was derived from. The page then says that the other row has its own source and holds. A row filter follows the same rule.
- The page computes nothing from a value and changes nothing in the files.

Run `python -m pytest -q tests/test_visualizer.py` for the checks on invented data. `python scripts/visualizer_benchmark.py VIEW.nq` measures the page in a headless Chromium (it needs Playwright) and prints counts, times and memory only.

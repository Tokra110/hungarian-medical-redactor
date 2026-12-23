# TableFormer -> ONNX runtime

Working ONNX Runtime port of Docling's TableFormer table-structure model.
This is now integrated through `medical_redactor_onnx/` so the app runtime can
use Docling-quality table reconstruction without PyTorch.

## Status: integrated, artifacts local

- `export_onnx.py` - low-level exporter for the accurate TableFormer checkpoint into three
  graphs: `encoder.onnx` (ResNet + tag-transformer encoder, runs once per
  table), `decoder_step.onnx` (one greedy step with layer-output cache), and
  `bbox_decoder.onnx` (per-cell bbox head, vectorized). Needs torch +
  onnxscript, export-time only.
- `../scripts/export_tableformer_onnx.py` - project-level wrapper that exports
  the runtime layout into `../models/tableformer-onnx/`.
- `../medical_redactor_onnx/tableformer_runtime.py` - the only numpy/onnxruntime
  port of `TableModel04_rs.predict()`, with the OTSL structure-error correction
  and horizontal-span bbox merging. The app ships this file.
- `../medical_redactor_onnx/tableformer_predictor.py` - torch-free subset of
  `TFPredictor.multi_table_predict()` used by Docling.
- `test_parity.py` - the proof of the code that ships: it draws an invented
  lab-report table and runs the original torch model and the shipped runtime on
  the identical tensor. The tag sequences must be identical and the numbers must
  match within 1e-3 (measured: bbox coords to ~5e-7). It skips without torch.

Artifacts are gitignored and reproduced from the project root with:

```bash
.venv/bin/python scripts/export_tableformer_onnx.py
.venv/bin/python scripts/make_models_manifest.py     # new sizes and hashes
.venv/bin/python onnx-tableformer/test_parity.py
```

The runtime expects them in `models/tableformer-onnx/`. The list of files is
`TABLEFORMER_REQUIRED_FILES` in `../medical_redactor_onnx/paths.py`.

## Numbers (CPU, warm)

| impl | ms/table |
|------|----------|
| torch | ~480 |
| onnxruntime (this port) | ~750 |

The ORT loop is unoptimized: it re-embeds the full tag sequence every step
and pays Python/session overhead per token. Known levers: IO binding, keeping
the embedding lookup incremental, fusing the argmax into the graph.

## Current tradeoffs

- The runtime uses the full cell-matching path (`do_cell_matching=True`):
  `CellMatcher` + `MatchingPostProcessor` snap predicted cells onto PDF text
  tokens. They are pure numpy, vendored in `medical_redactor_onnx/vendor/` so
  `docling-ibm-models` (which imports torch at module import time) is never
  imported at runtime. The earlier no-matching variant lost ~70% of table
  content on lab reports: do not go back to it.
- Preprocessing must match upstream exactly: normalize with `(img - 255*mean)/std`,
  cv2 bilinear resize to 448, then transpose to **(channels, width, height)**:
  the model is trained on that orientation; standard (C, H, W) mangles rows.
- Coordinate-space handling matters: crop in the resized 1024px page image,
  but translate predicted cell boxes back through the original Docling
  page-scale table bbox before Docling reads text.
- Keep `docling>=2.96,<2.97` pinned until this adapter is retested against a
  newer internal Docling table API.

## Check after a change

Equal tags and boxes on one table are not the whole proof. Convert an invented
document with several tables as well, and compare the rows of the output. A small
format difference inside a cell is normal. A missing row is a fault.

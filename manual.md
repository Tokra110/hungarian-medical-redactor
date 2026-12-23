# Orvosi dokumentum anonimizáló manual

How the redactor works and why. The brief is `AGENTS.md`. There is no session log by policy: never commit private information to this repo.

## Repository

- Public GitHub repo `Tokra110/hungarian-medical-redactor`. The app downloads its models from this repo's releases, so it must stay public or the downloader breaks.
- Commits use the anonymous identity in the repo's local git config (`Medical Redactor contributors`). Keep it, so no personal name enters the public history.
- Push, tag or publish a model release only when the maintainer asks. Pushing a `v*` tag runs `release.yml`, which publishes a GitHub Release.

## Architecture

| Path | What it does |
|---|---|
| `main.py` | Thin Qt entry point. Also `--selftest` and `--release-verify <dir>`. |
| `app_info.py` | Version, names, repository address, and the folders of the settings, the log and the models. |
| `redactor.py` | The public pipeline API: conversion, NER, regex rules, redaction. |
| `gui/` | PySide6 UI: `main_window.py`, `queue_model.py`, `models_dialog.py`, `parts.py` (shared parts), `theme.py`, `app.py` (starts Qt), `background.py` (every thread), `worker.py`, `settings.py`, `i18n.py` (every text). |
| `medical_redactor_onnx/` | Torch-free ONNX adapters for TableFormer and HuBERT NER, Docling registration and shims, model downloader (`download.py`), model paths (`paths.py`), `vendor/`. |
| `log_privacy.py` | Takes names and folders out of every log line. |
| `diagnostics.py` | Rotating log file; each line goes through `log_privacy.py`. |
| `release_harness.py` | The installed release gate that `--release-verify` runs. |
| `models_manifest.json` | Name, size and sha256 per model file, plus each model's `base_url`. |
| `models/` | Local model files, gitignored. |
| `scripts/` | `export_*_onnx.py` (torch, export venv only), `make_models_manifest.py`, `check_dependencies.py`, `verify_windows_installer.ps1`. |
| `onnx-tableformer/` | Exporter source that `scripts/export_tableformer_onnx.py` loads, and the parity check of the shipped table reader against the original (needs torch, run it as a script). |
| `packaging/` | PyInstaller spec, RPM spec and build script, Inno Setup script, system `.desktop` file. |
| `.github/workflows/release.yml` | Windows candidate on a manual run; full release on a `v*` tag. |
| `requirements*.txt` | Runtime (torch-free), build (adds PyInstaller), export (pulls torch). |
| `tests/test_one_source_*.py` | The guards of "One source for each thing" below. |

`main.py` stays thin, `gui/` holds all UI and `redactor.py` stays the public API.

## Pipeline

Per file, in `process_file_detailed`:

1. **Convert** the PDF to Markdown with Docling Slim, which keeps tables. Layout runs on Docling's ONNX engine, tables on our ONNX TableFormer, OCR on RapidOCR's ONNX backend (`english` model, enough for Latin text). A note spanning a full table row appears once, not once per cell. Pages read top to bottom (see "Page order"). A partial Docling result is reported, not hidden (see "Partial conversions").
2. **NER** (`_find_ner_pii`): ONNX HuBERT finds PER, LOC and ORG in 800-character chunks with a 200-character overlap. A second pass, shifted by half a stride, repairs entities cut at chunk edges. Its hits count only within 100 characters of a first-pass boundary; elsewhere they are mostly noise and ate lab analyte names like "Nátrium". Names in capitals are read a second time in normal letters, because the model does not know them in capitals; both readings must score 0.9 or more (`NER_CAPITALS_MIN_SCORE`). `_is_clinical` drops a hit that is a medical word: a word before a dose, points or "kór" ("Hamilton 19 pont"), or the first cell of a table row with a result. Hits under `NER_MIN_SCORE` (0.7; read the comment before changing it) are dropped.
3. **Regex** (`_find_regex_pii`): the Hungarian patterns below.
4. **Noise filter** (`_drop_isolated_midword_spans`): touching NER fragments are judged together. A fragment inside one word with no regex support is dropped, so clinical terms like `Hem|ogl|obin` survive. Fragmented names stay redacted, including known Hungarian case suffixes.
5. **Merge** (`_merge_spans`): overlapping spans join, and touching spans of one type too, so one name gives one placeholder. The span that starts first (then the longer one) keeps its label; on an exact tie NER wins because its spans come first.
6. **Neighbours:** what stands beside a find goes too: the other half of a name (`_find_name_halves`), the same full name or its last part elsewhere in the document (`_find_repeated_names`), the postal code before a town and the house number after a street, a birth date directly after the name of the patient (`_find_dates_beside_names`), and bare 5-6 digit stamp IDs within 60 characters of a name are redacted, because doctor stamps sit around the name. Then the spans merge again.
7. **Redact**: spans become typed placeholders such as `[REDACTED_TAJ]`. A name in the text also gets the number of the person (see "Numbered people").
8. **File names**: `redact_filename()` sends the file name through the same rules (steps 3 to 7), and also finds a full name without a label. The name model does not run on file names, because it takes document types for places. Examination dates stay: after a birth word only the first date goes, and a year before a word is never a postal code there.

Steps 3 to 6 are one function, `_find_all_pii`, for the text and for the file name.

## Hungarian PII patterns

- **Where a value ends:** free text (names, addresses, institutions) ends at the line end, or it takes the next label or date with it. The few exceptions need a clear sign: a title, a hyphen or a single name word at the line end beside a name label (`_LABELLED_NAME`), a street type at the start of the next line, a house number alone on the next line, and an address label before a postal code. Numbers with a fixed shape (TAJ, phone) may wrap over a line, because half a number must not leak. A label may be on another line than its value.
- **Label words:** a name or a town never contains a word of `_FORM_LABEL_WORDS` (lakcím, telefon, mintavétel ...), so the next label of a two-column box on the same line stays. Never add a real surname to that list, such as Orvos. Július and Április are first names too, so they count as a month only beside a day or a year.
- **TAJ number:** `\d{3}[-\s]?\d{3}[-\s]?\d{3}` with checksum validation (weights 3,7,3,7,3,7,3,7; mod 10). With a TAJ label in the 60 characters before it (or in a caption below), it goes also when the checksum is wrong, and directly after the label also when a digit is misread as a letter, stands in its own box or is one too many.
- **Institution codes stay:** 9-digit codes after `NNGYK:` or `NEAK:` often pass the TAJ checksum but identify the lab, not the patient. `_INSTITUTION_CODE_LABEL_RE` suppresses the TAJ match there.
- **Names by field label:** 30 Hungarian labels (beteg neve, anyja neve, születési neve ...) with accent-flexible matching (`[eé]`, `[aá]`, `[uü]`). The value can be title case or all caps and can sit on the next line (`_FIELD_SEP` includes `\n`).
- **Captions under a value:** the field rules read a label before its value, but some forms print the caption under the filled-in value. `_caption_below`, `_NAME_ABOVE_CAPTION_RE` and `_RECORD_ID_ABOVE_CAPTION_RE` read a caption alone on the next line for TAJ numbers, birth dates, names and record IDs. A next line with digits holds its own value, so it never counts as a caption.
- **Name shape:** `_HU_NAME_PART` is a capitalised Hungarian word, including the married suffix "né". `_HU_FULL_NAME` is 2 to 5 parts joined by spaces, hyphens, dashes or dots, never over a line end (except in `_LABELLED_NAME`).
- **Other name anchors:** "Dr." before or after a name (`_DR_PREFIX_NAME_RE`, `_DR_SUFFIX_NAME_RE`), a clinician title after a name ("<name> szakorvos"), and a name before "részére".
- **Doctor stamp IDs** (`DOCTOR_ID`): "EESZT: A12345", a bracketed ID after a name, a bare letter plus 5 digits after a name, the number after "Pecsét" or "P.H.", and the national number `O12345` anywhere. The stamp ID is public, so it would identify the redacted doctor.
- **Company IDs** (`COMPANY_ID`): cégjegyzékszám `##-##-######` and adószám `########-#-##`, no label needed.
- **Record IDs** (`RECORD_ID`, at least 4 digits, so that table row numbers stay; a complete date is never one): labelled naplószám, sorszám, rendelésazonosító, munkaszám, iktatószám, ügyiratszám and védettségi igazolvány szám values, plus the EESZT composite `<institution>-<year>-<serial>`, document numbers of 18 or more digits, and any code with letters beside "Azonosító". `_OWN_NUMBER` lists the labels of other numbers of a paper or a person (törzsszám, napló, vizsgálati szám, passport number ...). Numbers of devices, drugs and institutions stay. At merge the composite beats a false TAJ hit on its 9-digit start, because it is longer.
- **Phones:** +36, 0036 and 06 prefixes, also as `0630/123-4567` and `(06 30) 123 4567`, bare mobiles (`NN/NNN-NNNN`), bracketed landlines (`(06) NN-NNN-NNN`) and institutional slash forms with extensions (`NN/NNN - NNN/NNN`). After a label (Tel., Fax, Mobil) no prefix is needed, the digits can stand in any groups, and the next numbers of the same list go too. "06" is no prefix inside a longer number, after a year or in `0,06`.
- **Addresses:** street type words (utca, út, tér, körút ...) or their short forms (u., krt.) with the house number or plot number (`12345/2`), the floor and the door after it (`_FLOOR`), the town before it, and postal code plus town. After an address label a street needs no type. "Műtét u. 3 nappal" is no street.
- **Place names** (`LOCATION`): only the name model finds them. A town with its postal code is an address.
- **Institutions:** two or more capitalised words directly before Kórház (also Gyermekkórház), Klinika, Rendelőintézet, Egyetem and similar words, or one that ends in -i (Hársfalvi Kórház), for names that the model does not know. Never over a full stop or a dash, or a diagnosis goes with it ("Pneumonia. Kórházba").
- **Emails**, and **birth dates** (see below).

## Design decisions

- **Numbered people:** `_number_people` gives each person of one document a number in reading order: `[REDACTED_NAME_1]`. One number for two people misleads a reader more than two numbers for one person, so a name that is not sure gets no number: `[REDACTED_NAME]`.
  - The same words are the same person, in any order, in capitals, without accents or with a Hungarian ending. A shorter form ("Elek", "Teszt E.", "Minta Elek" for "Teszt-Minta Elek") counts when it fits one person only.
  - The label decides between people with one name (`_roles` reads the label in the 45 characters before a name, in the head of its table column, or in a caption below it). A name after "Anyja neve", "Kapcsolattartó", "felesége" and similar words is another person than the patient, and the name of a doctor, nurse or assistant too.
  - "Dr. Teszt" and "Teszt főorvos" are never the patient Teszt Elek. "Teszt Elekné" is not Teszt Elek, and "id." and "ifj." are two people.
  - A find that holds two full names ("Dr. Teszt Éva Dr. Minta Géza") becomes two finds (`_split_names`).
  - A misread name counts as a new person. When all labels stand first and all names after them, a mother with exactly the patient's name gets the patient's number.
  - The numbers start again in each document, so they do not link documents. File names and manual redaction use no numbers.
- **Only birth dates go:** `_DATE_PATTERNS` knows the forms of a date (1980.01.02, 1980. 1. 2., 1980. jan. 2., 1980. I. 2., 02/01/1980, 2 January 1980). A date goes only when `_is_birth_date` finds a birth keyword in the 80 characters before it, or in a caption alone on the next line. A recent date with an examination label (vizsgálat, mintavétel ...) after the birth keyword stays, and so does a later date behind the birth date. The same birth date is also redacted where it stands again with no label. Some forms print all values first and all labels below them: when a document has a birth label and no date was found for it, the oldest date goes, because nobody has an examination before the birth. Examination dates stay on purpose.
- **All names go, doctors included.**
- **Logs are safe to share:** a run first gives its file and folder names to `log_privacy.remember_private`, and `sanitize_log` then removes them from every line, also from error texts and from lines that Docling writes. For names that nobody remembered it masks whole paths and everything that ends in .pdf or .md. Our own messages never print a file or folder name.
- **Window log and log file say the same:** one helper sends each line to the window in the app language and to the log file in English.
- **Manual redact:** a card in the main window takes a value and replaces it in every `.md` file of a folder, after it has shown the number of places and asked. The full value is found with any separators; a name also in another order, with Hungarian endings, and by its parts. A part counts only as a whole word with a capital and 3 or more letters, so "Kis" does not touch "kismedence". A phone number is found with any prefix form. Other types never use parts, so a TAJ number does not remove a lab value. A renamed file never replaces another one.
- **Closing during a run:** the window waits for the file in work and then closes; a second close quits at once. A download that still runs after the window has closed gets 5 seconds, then the program quits. Output files are written through a temporary file, so none is left half written.
- **Two PDFs with the same output name:** redacted names can be equal. The window remembers for the session which PDF each output belongs to, so another PDF gets `name (2).md`, and the same PDF overwrites its own output. After a restart this memory is gone: a new PDF with the same redacted name then overwrites the old output.
- **Queue UI:** files or a folder go into a queue; Start runs `process_pdfs` on a `RedactionWorker` thread. Rows with zero names turn amber for manual review. So do "incomplete" rows, whose tooltip names the lost pages; Start runs them again.
- **Output location:** a footer menu picks "beside originals" (each `.md` next to its PDF) or a chosen folder.
- **UI language (HU default, EN):** strings live in `gui/i18n.py`, read through `t(key, **fmt)`; no Qt `.ts`/`tr()`. `MainWindow._retranslate()` is the only place that sets texts: it runs at the start and after each language switch. New UI text needs a key in both languages and a line in `_retranslate()`.
- **Model downloader:** the header model chip opens `ModelsDialog`. `medical_redactor_onnx/download.py` streams each missing file to `.part`, checks its sha256 against `models_manifest.json` and renames it into place. Both models share one `base_url` on the `models-v2` release, so file names must be unique (the manifest script enforces this). A model counts as installed only when every file has the size of the manifest, so after a new model release the app asks for the download again.
- **New weights, new tag:** re-exported weights go to a new release tag (`models-v2`, ...) with a regenerated manifest (`scripts/make_models_manifest.py --tag models-vN`). Never overwrite old assets: shipped app versions pin their manifest. Do not mark a model release as the latest release: the README links to the latest one for the app.
- **Torch-free runtime:** the runtime installs `docling-slim` and `onnxruntime` only. Export scripts use a separate venv that may pull torch.
- **Docling shims:** `install_docling_torch_free_shims()` turns off torch-based chart extraction, replaces the device resolver with CPU and adds small reading-order and list-item shims, so `docling-ibm-models` is never imported. That package declares torch as a required dependency, so it can never go into `requirements.txt`.
- **Page order:** `_sort_top_to_bottom` in `register_docling.py` replaces Docling's reading order model. Docling gives bottom-left coordinates, so a larger `t` is higher on the page. Boxes that overlap by more than half of the taller one count as one row and read left to right. It has no column detection: two text columns read row by row.
- **Partial conversions:** when a stage fails on some pages, Docling drops those pages and returns the rest as `PARTIAL_SUCCESS` with no exception. `convert_pdf_detailed` returns what is missing. `process_pdfs` saves the redacted rest with a warning note at the top of the file (a `>` quote in the app language that names the lost pages; it is added after redaction, so the rules never read it), sends a `FileEvent` with stage `partial` and logs a warning. `convert_pdf` and `process_file` have no way to report this, so they raise `PartialConversionError`. If every page fails, Docling raises and the file counts as failed.
- **Windows PDF backend:** on Windows the converter uses PDFium and passes the PDF as a stream, because docling-parse fails there on Unicode paths and on a missing glyph map.
- **Lean releases:** bundles ship without models (about 700 MB instead of 1.4 GB). The app downloads them on first run; Docling fetches its own layout and OCR models into the Hugging Face cache.

## One source for each thing

Each fact, rule, text and style has one place. A guard test fails when a known kind of copy comes back, and its message names the place to use. A guard reads the code for typical forms of a copy, so a new form can still pass: this table is the rule, the guard is the net. Before you add a constant, a list or a helper, look here.

| Thing | The one source | Guard: `tests/test_one_source_*.py` |
|---|---|---|
| Rules for personal data, placeholders, types, file states, limits | `redactor.py` | `rules` |
| Which files are PDFs | `redactor.pdf_files` | `rules` |
| Lines of a run, in the window and in the log file | `gui/i18n.py` (`run_*`), sent by one helper in `redactor.py` | `messages` |
| Every other text that a user reads, in both languages | `gui/i18n.py` | `words`, `window` |
| Cleaning of logs | `log_privacy.py` | `log` |
| Settings keys | `gui/settings.py` | `log` |
| Version, app names in code, folders, repository | `app_info.py` | `build`, `log`, `models` |
| Model names, files, "is it installed", hash | `paths.MODEL_FILES`, `download.py`, `models_manifest.json` | `models` |
| Table decoding | `medical_redactor_onnx/tableformer_runtime.py` | `table` |
| Colours, sizes, fonts, state colours | `gui/theme.py` | `look` |
| Cards, title rows, chips, boxes | `gui/parts.py` | `look` |
| Threads and how they stop | `gui/background.py` | `window` |
| Python version, forbidden packages | `.python-version`, `scripts/check_dependencies.py` | `build` |
| What the app removes, in README, manual and RPM text | types of `redactor.PLACEHOLDER_MAP` | `words`, `build` |

A new type of personal data therefore needs: the rule and its placeholder in `redactor.py`, a `type_<LABEL>` text, and its words in the README, this manual and the RPM description. The guards name each one that is missing.

Mirrored on purpose: the Windows folders are also typed in the installer script and its verifier (they cannot import Python), and the four vendored files repeat upstream code.

## Model locations

- `MEDICAL_REDACTOR_MODEL_DIR` overrides everything.
- Development: `models/tableformer-onnx/` and `models/hubert-ner-onnx/` in the repo. `models/` is gitignored except `.gitkeep`.
- Frozen Windows app: `models/` beside the executable, because the installer puts the app in the writable per-user `%LOCALAPPDATA%\Programs\Medical Redactor`. The first run moves models from the old `%LOCALAPPDATA%\medical-redactor\models`.
- Frozen Linux app: `~/.local/share/medical-redactor/models`, because the RPM install folder is read-only.

## Releases

- **Version:** raise `VERSION` in `app_info.py` first, then tag `v<VERSION>`. The build stops when the two differ. The window shows the version as the tooltip of its title.
- **Full Windows release gate** (`release.yml`): a manual run builds and checks a Windows and a Linux candidate without publishing. The Linux job checks its bundle in the same way, without the certificates of the build machine, because the package must bring its own (`_https_context`). A `v*` tag runs the same gates before it publishes. The installed candidate downloads and hashes the real models, starts with an empty Docling cache, redacts a Unicode-named table PDF and an image-only OCR PDF, checks content and file names and opens the real window. Then it upgrades over the newest published installer (from any release that has a `*-setup.exe`, not `releases/latest`, which can be a models release) and checks again. The first app release has no installer to upgrade from, so it skips only the upgrade checks. **Do not replace this gate with `--selftest`.** A check that fails or hangs ends with an error code, and the run prints the log of the app and the place where it stood (`hang.txt`).
- `--selftest` is the quick headless check: model manifest, imports, PDF backend, converter and, when models are present, NER.
- **Windows uninstall** asks whether to remove the downloaded models. Yes is the default, also for a silent uninstall; `/KEEPMODELS` keeps them. Yes removes both `{app}\models` and the old `%LOCALAPPDATA%\medical-redactor\models`. Diagnostic logs stay.

## Gotchas

- **Python 3.13 only.** 3.14 breaks the ML dependencies. `.python-version` holds the number for `setup.sh` and the release builds.
- **Never install full `docling`, torch, `onnx` or `onnxscript` for the runtime.** They belong in `requirements-export.txt` only; full Docling pulls torch back in.
- **Keep the docling-slim format extras** (`format-html`, `format-latex`, `format-markdown`, `format-office`). Docling's `document_converter.py` imports every format backend at module level, so without them `DocumentConverter` fails to import. `scipy` is also a real docling-slim dependency.
- **`transformers` stays in the runtime requirements.** NER loads `tokenizer.json` directly through `tokenizers.Tokenizer`, but docling-slim's ONNX layout engine imports `transformers.AutoImageProcessor` without declaring it.
- **Qt: PySide6-Essentials only** (QtCore, QtGui, QtWidgets). Never bring back full `PySide6`; the Addons half is about 400 MB.
- **Never enable truncation on the NER tokenizer.** Dropped tail tokens mean missed PII. Chunking handles length instead.
- **Keep the oversized-chunk halving.** 800-character chunks fit the 512-token limit for prose but not for dense Markdown tables, where lab values take about one token per digit or symbol. `_find_ner_pii` checks `count_tokens(chunk)` and halves oversized chunks before inference.
- **Build the Docling converter only through `build_docling_converter()`,** then reuse it across files. It registers the ONNX TableFormer and installs the torch-free shims before imports settle.
- **TableFormer is ours to maintain** until Docling ships an official torch-free table model. Validate on real lab tables before upgrading Docling.
- **TableFormer bbox clamp is a deliberate upstream deviation.** `multi_table_predict` clamps table boxes to the page and skips degenerate ones, because a slightly out-of-page box makes `cv2.resize` abort the whole page. Keep it when re-syncing with upstream.
- **TableFormer preprocessing is load-bearing.** `_prepare_image` must transpose to (channels, width, height), the orientation upstream trained on; (C, H, W) merges rows. Keep `do_cell_matching=True`: cell matching snaps predicted cells to the PDF text, and without it lab reports lose most of their table content.
- **A failed table step loses whole pages,** not only their tables, and every page in the same table batch. `build_docling_converter` sets `table_batch_size = 1`, so one bad page costs only itself (Docling's default of 4 cost four). The ONNX table model works page by page, so this is no slower.
- **`NER_MIN_SCORE` was tuned while pages read bottom to top.** Name model scores shift with the surrounding text. Check it on your own PDFs (`MEDICAL_REDACTOR_TEST_PDF_DIR`, see `tests/test_real_docs_optional.py`) before you rely on another threshold.
- **Test order:** `test_register_onnx_tableformer_replaces_docling_default` needs the shims not yet installed. It passes in the default file order, but fails if a file that builds a converter runs before it.
- **Vendored modules:** `medical_redactor_onnx/vendor/` holds four files from docling-ibm-models 3.13.2 with only the import paths changed. Re-sync them when you regenerate the ONNX files against a newer upstream.
- **HuBERT ONNX is fp32,** not quantized, so the NER model is still hundreds of MB. Per-table ONNX CPU inference can be slower than torch CPU.

## Validation

```bash
MEDICAL_REDACTOR_MODEL_DIR="$PWD/models" .venv/bin/python -m pytest -v
.venv/bin/python scripts/check_dependencies.py   # no forbidden package
du -sh .venv models

# optional check on a folder of your own PDFs
MEDICAL_REDACTOR_MODEL_DIR="$PWD/models" \
MEDICAL_REDACTOR_TEST_PDF_DIR="/path/to/pdfs" \
.venv/bin/python -m pytest tests/test_real_docs_optional.py -v

# frozen bundle check (after a PyInstaller build)
MEDICAL_REDACTOR_MODEL_DIR="$PWD/models" ./dist/medical-redactor/medical-redactor --selftest
```

## Config

User settings are in `~/.config/medical-redactor/settings.json`: `output_mode`, `output_dir`, `last_dir` and `language` (`"hu"` default or `"en"`). Every file and folder dialog starts at `last_dir` and updates it. Only the functions of `gui/settings.py` know these keys. Writes are read-modify-write, so keys do not overwrite each other. An old `save_beside` key is still read to derive `output_mode`.

## Desktop entry

The dev install is `~/.local/share/applications/medical-redactor.desktop`, pinned to KDE favorites. `Exec=` calls `.venv/bin/python main.py` with absolute paths and `Path=` sets the working directory; no `activate` is needed. **Never wrap the command in `bash -c '...'`:** the Desktop Entry spec only supports double quotes, so a single-quoted argument splits at spaces and the launch fails.

The RPM ships its own entry (`packaging/medical-redactor.desktop`, installed to `/usr/share/applications/`) that runs `/usr/bin/medical-redactor`.

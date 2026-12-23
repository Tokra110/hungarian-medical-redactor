# Orvosi dokumentum anonimizáló

Asztali alkalmazás, ami magyar orvosi PDF-leletekből Markdown szöveget készít, a személyes adatok nélkül. Az így kapott szöveget odaadhatod egy nyelvi modellnek (LLM), hogy összefoglalja vagy elmagyarázza a leleteidet.

[Bemutató videó kitalált adatokkal (39 másodperc)](https://github.com/Tokra110/hungarian-medical-redactor/releases/download/models-v2/medical-redactor-demo.mp4)

## Miért készült?

Abból jött az egész, hogy a leleteimet be akartam adni egy nyelvi modellnek: foglalja össze, magyarázza el, lehessen kérdezgetni. Csak épp a személyes adataimat nem akartam feltölteni sehova. Ez a program ezért előbb helyben anonimizálja a dokumentumot, és csak a kész szöveg megy tovább.

Minden a saját gépeden fut, CPU-n (ONNX Runtime, se PyTorch, se felhő). A dokumentumaid nem hagyják el a géped.

## Mit vesz ki, és mit hagy meg?

| Kiveszi | Megtartja |
|---|---|
| Nevek: beteg, hozzátartozó, orvos | Vizsgálati dátumok |
| TAJ-szám, születési dátum | Laborértékek, mértékegységek, referenciatartományok |
| Lakcím, helynevek, telefonszám, e-mail | A táblázatok szerkezete |
| Orvosi pecsétszám, naplószám, cégjegyzékszám, adószám | Leletek, vélemények, diagnózisok (BNO-kóddal) |
| Intézmények neve és címe | |
| Ugyanezeket a fájlnévből is (ott csak a szabályok dolgoznak, a névmodell nem) | |

![Egy kitalált laborlelet és a belőle készült Markdown egymás mellett. Ami kikerül, sárga keretet kap.](screenshots/result.png)

## Az alkalmazás

Ha a program egy nevet nem talált meg, a Kézi anonimizálás résznél minden kész fájlban kicserélheted. Csere előtt megmutatja, hány helyen változtatna.

![Az alkalmazás ablaka három feldolgozott kitalált lelettel](screenshots/app.png)

## Letöltés

A [legújabb kiadásnál](https://github.com/Tokra110/hungarian-medical-redactor/releases/latest):

- Windows: `*-setup.exe` (telepítő) vagy `*-windows-x86_64.zip` (telepítés nélkül)
- Linux: `*.rpm` (Fedora és társai) vagy `*-linux-x86_64.tar.gz`

Az első indításkor a program letölti a modelleket, ez kb. 654 MB.

## Hogyan működik?

1. A PDF-et a [Docling](https://github.com/docling-project/docling) alakítja Markdownná.
2. Egy magyar HuBERT NER-modell megkeresi a neveket, helyeket, intézményeket.
3. Magyar szabályok keresik a TAJ-számot (ellenőrzőösszeggel), a telefonszámokat, címeket, születési dátumokat és a mezőcímkék melletti neveket.
4. Minden találat típusjelölt helyőrzőt kap (`[REDACTED_TAJ]`, `[REDACTED_ADDRESS]`, ...), a fájlnévben is.
5. A nevek fájlonként számot kapnak (`[REDACTED_NAME_1]`, `[REDACTED_NAME_2]`, ...), így látszik, melyik név kié. A számozás minden fájlban elölről indul, ezért két fájl számai nem függnek össze. Ha nem biztos, kihez tartozik egy név, szám nélkül marad.

> Csak EESZT-ből letöltött dokumentumokkal teszteltem: labor, ambuláns lap, képalkotó leletek. Más forrásból jövő PDF (magánklinika saját sablonja, papírról szkennelt lelet) működhet, de nincs validálva. Ilyenkor különösen alaposan nézd át az eredményt.

> A gépi anonimizálás sosem tökéletes. Mielőtt bárhova továbbadod a kimenetet, olvasd át.

---

# Technical documentation (English)

Desktop app (PySide6) that turns Hungarian medical PDFs into Markdown with the personal data removed, so the text can go to an LLM for a summary or an explanation. PII detection runs in two layers: a Hungarian HuBERT NER model (ONNX) plus Hungarian-specific regexes. Inference is local, CPU-only, torch-free.

It removes names (patients, relatives, doctors), TAJ numbers, birth dates, addresses, place names, phone numbers, e-mail addresses, institution names, doctor stamp numbers, company and tax numbers and record numbers. In file names the rules do the same work, without the name model, so a name in lower case or a place name can stay there. It keeps examination dates, lab values with units and reference ranges, table structure, findings and diagnoses.

The app works and has tests, but treat it as a work in progress. The app downloads its HuBERT and TableFormer ONNX models from the public `models-v2` GitHub Release on first use. Validation so far covers EESZT documents only (see the Hungarian note above).

## Pipeline

1. PDF to markdown with Docling (slim, torch-free): ONNX layout analysis, an app-local ONNX port of the TableFormer table-structure model, RapidOCR for scanned pages. Lab tables come through with structure intact.
2. NER pass: the HuBERT token classifier finds persons, locations, organizations.
3. Regex pass: TAJ numbers (with checksum validation), phone numbers, e-mail addresses, addresses, birth dates, institutions, stamp, company and record numbers. Exam dates are kept on purpose; only dates near birth-related keywords are redacted. Names are also caught next to 30 Hungarian field labels ("beteg neve", "anyja neve", ...).
4. Redaction: matched spans become typed placeholders (`[REDACTED_TAJ]`, `[REDACTED_ADDRESS]`, ...). Output file names go through the same rules.
5. People: the names in a file get numbers (`[REDACTED_NAME_1]`, `[REDACTED_NAME_2]`, ...), so a reader can tell people apart. The numbers start again in each file and do not link files. A name that can belong to two people gets no number.

## Running from source

Requires Python 3.13 (several ML dependencies don't support 3.14 yet).

```bash
bash setup.sh                 # creates .venv, installs torch-free runtime deps
.venv/bin/python main.py
```

Model artifacts (about 654 MB: HuBERT NER + TableFormer as ONNX) are not tracked in git. The in-app downloader fetches them from the public `models-v2` GitHub Release and verifies every file against the size and SHA-256 recorded in `models_manifest.json`.

You can also regenerate them locally with the export scripts. That needs a separate venv from `requirements-export.txt`, which pulls torch:

```bash
python scripts/export_hubert_onnx.py
python scripts/export_tableformer_onnx.py
python scripts/make_models_manifest.py   # writes the new sizes and hashes to models_manifest.json
```

Without the last step the app sees a new export as incomplete and offers the download.

## Release builds

`packaging/` holds the PyInstaller, RPM, and Inno Setup definitions. `.github/workflows/release.yml` builds Linux (tar.gz + rpm) and Windows artifacts on version tags. Windows users can choose the standard per-user installer (`*-setup.exe`) or a portable zip. The installer adds a Start menu shortcut, supports normal Windows uninstall, and optionally creates a desktop shortcut. Bundles ship without models; the in-app downloader fetches them on first run. On Windows, downloaded models and diagnostic logs live beside the installed executable under `models\` and `logs\`. The uninstall window has a checkbox for the downloaded models. It is selected, so they are removed; clear it to keep them for a later installation. Diagnostic logs stay. Models that an old version saved in the per-user data directory are moved automatically.

Before publishing, the Windows release gate installs the candidate, downloads and hashes the real HuBERT and TableFormer models, starts from an empty Docling cache, processes a vector PDF with a table and an image-only OCR PDF, checks the redacted contents and filenames, opens the real Qt window, then upgrades the newest published installer and repeats the verification while confirming that models and logs survived. The first app release had no earlier installer, so it skipped only that upgrade step. A manual workflow run performs the same Windows check without publishing anything.

## Model attribution

The app runs third-party models. The weights are not ours and keep their original licenses:

| Model | Source | License |
|---|---|---|
| Hungarian HuBERT NER | [NYTK/named-entity-recognition-nerkor-hubert-hungarian](https://huggingface.co/NYTK/named-entity-recognition-nerkor-hubert-hungarian) | Apache-2.0 |
| TableFormer (table structure) | [docling-project/docling-models](https://huggingface.co/docling-project/docling-models) (IBM Research) | Apache-2.0 / CDLA-Permissive-2.0 |
| PP-OCR models (via RapidOCR) | [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | Apache-2.0 |

The NER and TableFormer weights were converted to ONNX for torch-free CPU inference, otherwise unmodified. `medical_redactor_onnx/vendor/` contains cell-matching modules from [docling-ibm-models](https://github.com/docling-project/docling-ibm-models) (MIT) with import paths rewritten.

## License

[MIT](LICENSE) for the code in this repository. Model weights keep their upstream licenses, see above.

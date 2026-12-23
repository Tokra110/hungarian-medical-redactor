"""Every text that a user can read, in both languages (HU default, EN).

No Qt imports: strings only. Widgets read `t(key)` when they are built and
again in `MainWindow._retranslate()` after the language switch. The pipeline
reads the same table for the lines that it shows in the window's log.

`{...}` values that come from a list in the code (the states of a file, the
types of personal data, the names of buttons) are filled in from that list.
Do not type such a list into a text: tests/test_one_source_words.py fails.
"""

LANGUAGES = ("hu", "en")
_DEFAULT = "hu"

_lang = _DEFAULT


def set_language(lang: str) -> None:
    global _lang
    if lang in LANGUAGES:
        _lang = lang


def get_language() -> str:
    return _lang


def text_in(lang: str, key: str, **kwargs) -> str:
    """One text in a named language. The log file always takes "en"."""
    entry = _STRINGS.get(key)
    if entry is None:
        return key
    text = entry[lang]
    return text.format(**kwargs) if kwargs else text


def t(key: str, **kwargs) -> str:
    """One text in the language of the app."""
    return text_in(_lang, key, **kwargs)


def tn(key: str, n: int, **kwargs) -> str:
    """A text with a count: takes `<key>_one` or `<key>_many`."""
    return t(f"{key}_one" if n == 1 else f"{key}_many", n=n, **kwargs)


class TranslatedError(Exception):
    """An error whose message a user reads. `str()` is English, for the log file."""

    def __init__(self, key: str, **params):
        super().__init__(text_in("en", key, **params))
        self.key = key
        self.params = params

    def user_text(self) -> str:
        return t(self.key, **self.params)


_STRINGS: dict[str, dict[str, str]] = {
    # --- header / window ---
    "app_title": {
        "hu": "Orvosi dokumentum anonimizáló",
        "en": "Medical document anonymizer",
    },
    "version_tip": {"hu": "Verzió: {version}", "en": "Version: {version}"},
    "lang_tooltip": {
        "hu": "Az alkalmazás nyelvének váltása",
        "en": "Switch the language of the app",
    },
    "chip_ready": {"hu": "Modellek készen", "en": "Models ready"},
    "chip_missing": {"hu": "Modellek letöltése", "en": "Download models"},
    "chip_tooltip": {
        "hu": (
            "Az anonimizáláshoz két helyi MI-modell szükséges: egy magyar név- és "
            "helyfelismerő (HuBERT NER) és egy táblázatolvasó (TableFormer). Ez a "
            "jelvény mutatja, hogy mindkettő megvan-e. Kattints rá az állapotért "
            "vagy a hiányzók letöltéséhez. Amíg nincs meg mindkettő, az anonimizálás "
            "nem indul el."
        ),
        "en": (
            "Redaction needs two local AI models: a Hungarian name and place detector "
            "(HuBERT NER) and a table reader (TableFormer). This chip shows whether "
            "both are present. Click it to see the status or to download what is "
            "missing. Redaction does not start until both are ready."
        ),
    },
    "banner_missing": {
        "hu": "Hiányoznak a modellfájlok, ezért az anonimizálás nem indul el.",
        "en": "Model files are missing, so redaction cannot start.",
    },
    # --- queue card ---
    "queue_title": {"hu": "Feldolgozási sor", "en": "Processing queue"},
    "count_empty": {"hu": "A sor üres", "en": "Queue empty"},
    "count_files_one": {"hu": "{n} fájl", "en": "{n} file"},
    "count_files_many": {"hu": "{n} fájl", "en": "{n} files"},
    "add_files": {"hu": "PDF fájlok hozzáadása", "en": "Add PDF files"},
    "add_folder": {"hu": "Mappa hozzáadása", "en": "Add folder"},
    "add_folder_tooltip": {
        "hu": (
            "A mappában közvetlenül található összes PDF hozzáadása a sorhoz. "
            "Az almappákat nem vizsgálja. Egy mappát az ablakra is ráhúzhatsz."
        ),
        "en": (
            "Add every PDF that is directly in a folder to the queue. Sub-folders "
            "are not scanned. You can also drag a folder onto the window."
        ),
    },
    "clear": {"hu": "Sor kiürítése", "en": "Clear queue"},
    "clear_tooltip": {
        "hu": (
            "Minden fájl eltávolítása a sorból. Feldolgozás közben nem használható. "
            "A lemezen lévő fájlokat nem érinti."
        ),
        "en": (
            "Remove every file from the queue. Not available during processing. "
            "Files on disk are not touched."
        ),
    },
    "drop_hint": {
        "hu": "vagy húzz PDF fájlokat, mappákat bárhová az ablakban",
        "en": "or drop PDF files or folders anywhere in this window",
    },
    "remove_from_queue": {"hu": "Eltávolítás a sorból", "en": "Remove from queue"},
    "table_tooltip": {
        "hu": (
            "Minden sor egy PDF.\n"
            "• {file}: a PDF neve\n"
            "• {status}: {states}\n"
            "• {counted}: az adott típusból hány lett anonimizálva\n"
            "• {total}: hány adatot anonimizált a fájlban összesen\n"
            "Ha egy fájlban nem talált nevet, a sora borostyánsárga. Ezt érdemes kézzel "
            "ellenőrizni.\n"
            "A hiányos fájl sora is borostyánsárga: a kimenetből oldalak hiányoznak, ezért "
            "vesd össze az eredetivel."
        ),
        "en": (
            "Each row is one PDF.\n"
            "• {file}: the name of the PDF\n"
            "• {status}: {states}\n"
            "• {counted}: how many of that type were redacted\n"
            "• {total}: how many items were redacted in the file in all\n"
            "If no name was found in a file, its row is amber. Check that file by hand.\n"
            "The row of an incomplete file is amber too: pages are missing from the output, so "
            "compare it with the original."
        ),
    },
    # --- footer / run control ---
    "start": {"hu": "Indítás", "en": "Start"},
    "start_tooltip": {
        "hu": (
            "A sorban lévő összes PDF anonimizálása. Minden fájl Markdownná alakul, és "
            "ezek helyére típusjelölt helyőrző kerül: {types}. A nevek fájlonként számot "
            "kapnak ({person}), így látszik, ki kicsoda. A kimenet helyét az "
            "alsó gombsorban választhatod ki. A vizsgálati dátumok szándékosan megmaradnak."
        ),
        "en": (
            "Redact every queued PDF. Each file becomes Markdown, and a typed "
            "placeholder replaces these: {types}. The names in a file get numbers "
            "({person}), so you can tell people apart. You can choose where the "
            "output goes in the bottom row of buttons. Examination dates are kept on purpose."
        ),
    },
    "stop": {"hu": "Leállítás", "en": "Stop"},
    "stop_tooltip": {
        "hu": (
            "Leállítás, amint az éppen feldolgozott fájl kész. A már kész fájlok "
            "kimenete megmarad, a többi a sorban marad."
        ),
        "en": (
            "Stop when the file in work is finished. Finished files keep their "
            "output, the rest stay in the queue."
        ),
    },
    "output_beside": {"hu": "Az eredetiek mellé", "en": "Beside originals"},
    "output_choose": {"hu": "Mappa választása…", "en": "Choose folder…"},
    "output_btn": {"hu": "Kimenet: {where}", "en": "Output: {where}"},
    "output_tooltip": {
        "hu": (
            "Hová kerülnek az anonimizált .md fájlok:\n"
            "• {beside}: minden .md a forrás PDF mellé kerül\n"
            "• {choose} az összes kimenet egy általad választott mappába kerül\n"
            "Az alkalmazás megjegyzi a választást."
        ),
        "en": (
            "Where the redacted .md files go:\n"
            "• {beside}: each .md is saved next to its source PDF\n"
            "• {choose} all output goes to one folder that you pick\n"
            "The app remembers your choice."
        ),
    },
    "activity_converting": {"hu": "{name} átalakítása…", "en": "Converting {name}…"},
    "activity_redacting": {"hu": "{name} anonimizálása…", "en": "Redacting {name}…"},
    "activity_stopping": {
        "hu": "Leállítás az aktuális fájl után…",
        "en": "Stopping after the current file…",
    },
    "activity_closing": {
        "hu": (
            "Az ablak bezárul, amint az aktuális fájl kész. Ha most azonnal ki akarsz "
            "lépni, zárd be még egyszer."
        ),
        "en": (
            "The window closes when the current file is finished. Close it once more "
            "to quit now."
        ),
    },
    # --- manual redact card ---
    "manual_title": {"hu": "Kézi anonimizálás", "en": "Manual redact"},
    "manual_hint": {
        "hu": "érték cseréje az exportált .md fájlokban",
        "en": "replace a value in the exported .md files",
    },
    "manual_section_tip": {
        "hu": (
            "Utólagos tisztítás mindarra, amit az automatikus anonimizálás kihagyott. "
            "Futtasd a feldolgozás után: írj be egy pontos értéket (pl. egy beteg "
            "nevét), és a választott mappa minden .md fájljában lecserélődik."
        ),
        "en": (
            "A cleanup for anything that the automatic redaction missed. Run it after "
            "processing: type an exact value (e.g. a patient's name), and it is "
            "replaced in every .md file of the chosen folder."
        ),
    },
    "manual_value_label": {"hu": "Érték", "en": "Value"},
    "manual_example": {"hu": "Kiss Pál", "en": "Kiss Pál"},
    "manual_value_tip": {
        "hu": (
            "Az eltávolítandó szöveg, betűre pontosan, pl. „{example}” vagy egy "
            "telefonszám. "
            "Egy névnél a felcserélt, kötőjeles, egybeírt és ragozott alakot is "
            "megtalálja, és a név részeit is, ha önálló szóként állnak."
        ),
        "en": (
            "The exact text to remove, e.g. \"{example}\" or a phone number. For a "
            "name it also finds the reordered, hyphenated, joined and inflected forms, "
            "and the parts of the name when they stand alone as words."
        ),
    },
    "manual_type_label": {"hu": "Típus", "en": "Type"},
    "manual_type_tip": {
        "hu": "Melyik helyőrző kerül az érték helyére:\n{types}",
        "en": "Which placeholder replaces the value:\n{types}",
    },
    "manual_folder_label": {"hu": "Mappa", "en": "Folder"},
    "manual_folder_tip": {
        "hu": (
            "A már exportált .md fájlok mappája. Alapból a kimeneti mappa. A csere a "
            "benne lévő összes .md fájlon lefut."
        ),
        "en": (
            "The folder with the .md files that you already exported. It starts as the "
            "output folder. The replacement runs on every .md file in it."
        ),
    },
    "exported_folder": {
        "hu": "Az exportált .md fájlok mappája",
        "en": "Folder with the exported .md files",
    },
    "browse": {"hu": "Tallózás…", "en": "Browse…"},
    "manual_run": {"hu": "Anonimizálás minden fájlban", "en": "Redact in all files"},
    "manual_run_tooltip": {
        "hu": (
            "A fenti érték cseréje a mappa összes .md fájljában. Előbb megmutatja, "
            "hány helyen cserélne, és megerősítést kér."
        ),
        "en": (
            "Replace the value above in every .md file of the folder. It first shows "
            "how many places it would change and asks you to confirm."
        ),
    },
    "manual_confirm": {
        "hu": (
            "Cserék száma: {count}\nMódosuló fájlok: {files}\n\n"
            "A csere nem vonható vissza."
        ),
        "en": (
            "Places to replace: {count}\nFiles to change: {files}\n\n"
            "You cannot undo this."
        ),
    },
    "manual_replace": {"hu": "Csere", "en": "Replace"},
    "activity_manual": {
        "hu": "Kézi anonimizálás folyamatban…",
        "en": "Manual redaction in progress…",
    },
    # --- types of personal data: one key for each type of redactor.py ---
    "type_NAME": {"hu": "név", "en": "name"},
    "type_TAJ": {"hu": "TAJ-szám", "en": "TAJ number"},
    "type_PHONE": {"hu": "telefonszám", "en": "phone number"},
    "type_EMAIL": {"hu": "e-mail-cím", "en": "e-mail address"},
    "type_DATE_OF_BIRTH": {"hu": "születési dátum", "en": "birth date"},
    "type_ADDRESS": {"hu": "lakcím vagy postai cím", "en": "street or postal address"},
    "type_LOCATION": {"hu": "helynév", "en": "place name"},
    "type_ORGANIZATION": {"hu": "intézmény", "en": "institution"},
    "type_DOCTOR_ID": {"hu": "orvosi pecsétszám", "en": "doctor stamp number"},
    "type_COMPANY_ID": {"hu": "cégjegyzékszám vagy adószám", "en": "company or tax number"},
    "type_RECORD_ID": {"hu": "naplószám vagy más iratszám", "en": "record number"},
    "type_CUSTOM": {"hu": "bármi más", "en": "anything else"},
    # --- log section ---
    "log_title": {"hu": "Napló", "en": "Log"},
    "log_hint": {
        "hu": "tisztított, biztonságosan megosztható",
        "en": "sanitized, safe to share",
    },
    # --- file dialogs ---
    "dlg_pdf_filter": {"hu": "PDF fájlok ({patterns})", "en": "PDF files ({patterns})"},
    "dlg_add_folder": {"hu": "A PDF-ek mappája", "en": "Folder with PDF files"},
    "dlg_output_folder": {"hu": "Kimeneti mappa választása", "en": "Choose output folder"},
    # --- answers to a click, shown under the progress bar and in the log ---
    "notice_no_new": {
        "hu": "Nincs új PDF, amit hozzá lehetne adni.",
        "en": "No new PDF files to add.",
    },
    "notice_models_missing": {
        "hu": "Előbb töltsd le a modelleket: kattints a fejlécben a jelvényre.",
        "en": "Download the models first: click the chip in the header.",
    },
    "notice_nothing": {
        "hu": "Nincs feldolgozásra váró fájl. Adj hozzá PDF fájlokat.",
        "en": "No file is waiting. Add PDF files.",
    },
    "notice_enter_value": {
        "hu": "Írd be az anonimizálandó értéket.",
        "en": "Enter a value to redact.",
    },
    "notice_pick_folder": {
        "hu": "Válaszd ki az exportált .md fájlok mappáját.",
        "en": "Pick the folder with the exported .md files.",
    },
    "notice_manual_none": {
        "hu": "Ez az érték a mappa egyetlen .md fájljában sem szerepel.",
        "en": "No .md file in the folder contains this value.",
    },
    "notice_manual_done": {
        "hu": "Kézi anonimizálás kész. Cserék: {count}, módosított fájlok: {files}.",
        "en": "Manual redaction finished. Replaced: {count}, files changed: {files}.",
    },
    "notice_manual_failed": {
        "hu": "A kézi anonimizálás nem sikerült: {detail}",
        "en": "Manual redaction failed: {detail}",
    },
    # --- queue table model: one status key for each stage of redactor.Stage ---
    "col_file": {"hu": "Fájl", "en": "File"},
    "col_status": {"hu": "Állapot", "en": "Status"},
    "col_names": {"hu": "Nevek", "en": "Names"},
    "col_taj": {"hu": "TAJ", "en": "TAJ"},
    "col_dates": {"hu": "Dátumok", "en": "Dates"},
    "col_addr": {"hu": "Címek", "en": "Addresses"},
    "col_total": {"hu": "Összes", "en": "Total"},
    "status_queued": {"hu": "Sorban", "en": "Queued"},
    "status_converting": {"hu": "Átalakítás…", "en": "Converting…"},
    "status_redacting": {"hu": "Anonimizálás…", "en": "Redacting…"},
    "status_done": {"hu": "Kész", "en": "Done"},
    "status_partial": {"hu": "Hiányos", "en": "Incomplete"},
    "status_failed": {"hu": "Hiba", "en": "Failed"},
    "zero_names": {"hu": "0 név", "en": "0 names"},
    "failed_tooltip": {
        "hu": "Ezt a fájlt nem sikerült feldolgozni. A hiba részletei:\n{detail}",
        "en": "This file could not be processed. Details of the error:\n{detail}",
    },
    "partial_tooltip": {
        "hu": (
            "A kimenet elkészült, de hiányos: nem minden oldalt sikerült feldolgozni, "
            "és az elveszett oldalak tartalma nincs a fájlban. Vesd össze az eredeti "
            "PDF-fel, vagy indítsd újra. A hiba részletei:\n{detail}"
        ),
        "en": (
            "The output was saved but is incomplete: not every page could be "
            "processed, and the content of the lost pages is not in the file. Compare "
            "it with the original PDF or run it again. Details of the error:\n{detail}"
        ),
    },
    # Written at the top of a saved file that has pages missing.
    "partial_file_note_one": {
        "hu": (
            "> **Figyelem: hiányos átalakítás.** Az eredeti PDF {pages} oldala "
            "hiányzik ebből a fájlból, mert nem sikerült feldolgozni. Vesd össze "
            "az eredeti PDF-fel."
        ),
        "en": (
            "> **Warning: incomplete conversion.** Page {pages} of the original PDF "
            "is missing from this file because it could not be processed. Compare "
            "it with the original PDF."
        ),
    },
    "partial_file_note_many": {
        "hu": (
            "> **Figyelem: hiányos átalakítás.** Az eredeti PDF {pages} oldala "
            "hiányzik ebből a fájlból, mert nem sikerült feldolgozni. Vesd "
            "össze az eredeti PDF-fel."
        ),
        "en": (
            "> **Warning: incomplete conversion.** Pages {pages} of the original "
            "PDF are missing from this file because they could not be processed. "
            "Compare it with the original PDF."
        ),
    },
    "partial_file_note_unknown": {
        "hu": (
            "> **Figyelem: hiányos átalakítás.** Az eredeti PDF egyes részei "
            "hiányoznak ebből a fájlból, mert nem sikerült feldolgozni. Vesd "
            "össze az eredeti PDF-fel."
        ),
        "en": (
            "> **Warning: incomplete conversion.** Parts of the original PDF are "
            "missing from this file because they could not be processed. Compare "
            "it with the original PDF."
        ),
    },
    # --- lines of a run: the window shows them in the app language, the log
    #     file gets the same line in English ---
    "run_log_file": {"hu": "Részletes napló: {path}", "en": "Detailed log: {path}"},
    "run_loading_converter": {
        "hu": "Feldolgozandó PDF: {total}. A PDF-átalakító betöltése…",
        "en": "PDFs to process: {total}. Loading the PDF converter…",
    },
    "run_loading_ner": {
        "hu": "A magyar névfelismerő modell betöltése…",
        "en": "Loading the Hungarian name model…",
    },
    "run_models_loaded": {"hu": "A modellek betöltve.", "en": "Models loaded."},
    "run_converting": {"hu": "{file}: átalakítás…", "en": "{file}: converting…"},
    "run_incomplete": {
        "hu": "  FIGYELEM: hiányos átalakítás, tartalom veszett el: {detail}",
        "en": "  WARNING: incomplete conversion, content is missing: {detail}",
    },
    "run_extracted": {
        "hu": "  Kinyert karakterek: {chars}. Személyes adatok keresése…",
        "en": "  Characters extracted: {chars}. Looking for personal data…",
    },
    "run_hits": {
        "hu": "  Találatok: névmodell {ner}, szabályok {rules}, összevonva {merged}",
        "en": "  Hits: name model {ner}, rules {rules}, merged {merged}",
    },
    "run_breakdown": {"hu": "  Típusok: {counts}", "en": "  Types: {counts}"},
    "run_no_pii": {
        "hu": "  FIGYELEM: egyetlen személyes adatot sem talált.",
        "en": "  WARNING: no personal data found at all.",
    },
    "run_saved": {"hu": "  Mentve: {file}", "en": "  Saved: {file}"},
    "run_failed": {"hu": "  HIBA, {file}: {detail}", "en": "  ERROR, {file}: {detail}"},
    "run_stopped": {
        "hu": "Leállítva. Elkészült fájlok: {finished}.",
        "en": "Stopped. Finished files: {finished}.",
    },
    "run_done": {
        "hu": "Kész. Sikeres: {done}/{total}.",
        "en": "Done. Successful: {done}/{total}.",
    },
    "run_done_incomplete": {
        "hu": "Kész. Sikeres: {done}/{total}. Hiányos, lásd fent: {incomplete}.",
        "en": "Done. Successful: {done}/{total}. Incomplete, see above: {incomplete}.",
    },
    "run_output_beside": {
        "hu": "A kimenet az eredeti PDF-ek mellett van.",
        "en": "The output is next to the original PDFs.",
    },
    "run_output_folder": {
        "hu": "A kimenet a választott mappában van.",
        "en": "The output is in the folder that you chose.",
    },
    "run_fatal": {
        "hu": "A feldolgozás leállt egy hiba miatt: {detail}",
        "en": "Processing stopped because of an error: {detail}",
    },
    # --- models dialog: one model_<name> key for each model in the manifest ---
    "models_title": {"hu": "Modellfájlok", "en": "Model files"},
    "model_hubert-ner-onnx": {
        "hu": "Magyar név- és helyfelismerő (HuBERT NER)",
        "en": "Hungarian name and place detector (HuBERT NER)",
    },
    "model_tableformer-onnx": {
        "hu": "Táblázatolvasó (TableFormer)",
        "en": "Table reader (TableFormer)",
    },
    "size_mb": {"hu": "kb. {mb} MB", "en": "about {mb} MB"},
    # Qt fills in the numbers of the progress bar.
    "progress_mb": {"hu": "{done} / {total} MB", "en": "{done} / {total} MB"},
    "installed": {"hu": "Telepítve", "en": "Installed"},
    "download": {"hu": "Letöltés", "en": "Download"},
    "cancel": {"hu": "Mégse", "en": "Cancel"},
    "close": {"hu": "Bezárás", "en": "Close"},
    "model_folder": {"hu": "Modellmappa: {dir}", "en": "Model folder: {dir}"},
    "dl_failed_title": {"hu": "A letöltés sikertelen", "en": "Download failed"},
    "err_no_source": {
        "hu": "Ehhez a modellhez nincs letöltési forrás: {model}.",
        "en": "There is no download source for this model: {model}.",
    },
    "err_no_files": {
        "hu": "Ehhez a modellhez nincs fájllista: {model}.",
        "en": "There is no file list for this model: {model}.",
    },
    "err_download": {
        "hu": "Nem sikerült letölteni: {file}. A hiba részletei: {detail}",
        "en": "Could not download {file}. Details of the error: {detail}",
    },
    "err_checksum": {
        "hu": "A letöltött fájl sérült, ezért a program törölte: {file}. Próbáld újra.",
        "en": "The downloaded file is damaged and was removed: {file}. Try again.",
    },
}

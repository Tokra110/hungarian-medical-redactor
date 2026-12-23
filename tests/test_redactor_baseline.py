import re
import time
from pathlib import Path

import pytest

from redactor import process_file


def test_generated_medical_pdf_fixture_exists(generated_medical_pdf):
    assert generated_medical_pdf.exists()
    assert generated_medical_pdf.stat().st_size > 0


def test_core_redaction_preserves_non_birth_exam_date(tmp_path):
    from conftest import EmptyNerPipeline, FakeConverter

    markdown = """
Beteg neve: Teszt Elek
TAJ szam: 123 456 789
Szuletesi datum: 1980. 01. 02.
Vizsgalat datuma: 2026. 07. 05.
Email: teszt.elek@example.com
Telefon: +36 30 123 4567

| Vizsgalat | Eredmeny | Egyseg | Referencia |
| --- | --- | --- | --- |
| GGT | 45 | U/l | 0-55 |
"""

    pdf_path = tmp_path / "Teszt Elek lelet.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")

    redacted = process_file(
        str(pdf_path),
        EmptyNerPipeline(),
        FakeConverter(markdown),
    )

    assert "Teszt Elek" not in redacted
    assert "123 456 789" not in redacted
    assert "1980. 01. 02." not in redacted
    assert "teszt.elek@example.com" not in redacted
    assert "+36 30 123 4567" not in redacted
    assert "[REDACTED_NAME_1]" in redacted
    assert "[REDACTED_DOB]" in redacted
    assert "Vizsgalat datuma: 2026. 07. 05." in redacted
    assert "| GGT | 45 | U/l | 0-55 |" in redacted


def test_birth_date_preceded_by_place_on_own_line_is_redacted(tmp_path):
    from conftest import EmptyNerPipeline, FakeConverter

    # Common ambulance-sheet layout: the label and the value end up on
    # separate markdown lines, and the value line starts with the birth place.
    markdown = """
Szül. hely, idő:

Mintafalva 1990.02.03. (36 éves)

Ellátás kezdete: 2026.09.08. 08:30
"""

    pdf_path = tmp_path / "lelet.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")

    redacted = process_file(
        str(pdf_path),
        EmptyNerPipeline(),
        FakeConverter(markdown),
    )

    assert "1990.02.03" not in redacted
    assert "[REDACTED_DOB]" in redacted
    assert "Ellátás kezdete: 2026.09.08. 08:30" in redacted


def test_redact_filename_keeps_document_type_suffix():
    from redactor import redact_filename

    assert (
        redact_filename("Szalai Péter - Lelet 2025-01-15.pdf")
        == "[REDACTED_NAME] - Lelet 2025-01-15"
    )
    assert (
        redact_filename("Berta Anna - Vizsgálat 2025-01-15.pdf")
        == "[REDACTED_NAME] - Vizsgálat 2025-01-15"
    )


def _regex_redact(markdown: str) -> str:
    from redactor import _find_regex_pii, _merge_spans, _redact

    return _redact(markdown, _merge_spans(_find_regex_pii(markdown)))


def test_parenthesized_landline_and_fax_numbers_are_redacted():
    redacted = _regex_redact(
        "Tel.: (06) 31-234-567, Fax: (82) 62-345-678\n"
    )

    assert "(06) 31-234-567" not in redacted
    assert "(82) 62-345-678" not in redacted
    assert redacted.count("[REDACTED_PHONE]") == 2


def test_slash_landlines_and_extensions_are_redacted():
    redacted = _regex_redact(
        "Elérhetőség (telefon) Központ:82/234 - 567, Rendelő:94/345 - 678/123\n"
    )

    assert "82/234 - 567" not in redacted
    assert "94/345 - 678/123" not in redacted
    assert redacted.count("[REDACTED_PHONE]") == 2


def test_dr_prefixed_names_are_redacted_without_ner():
    redacted = _regex_redact(
        "## Dr.Vadas\n\nBeutaló: dr.Balogh Ede\n\nKonzulens orvos: Dr. Fehér Éva\n"
        "Mellkas felvétel\n\nDr. Kis\n"
    )
    for leaked in ("Vadas", "Balogh", "Fehér", "Kis"):
        assert leaked not in redacted
    assert "[REDACTED_NAME]" in redacted


def test_dr_suffixed_name_is_redacted():
    redacted = _regex_redact("Validáló: Szalai Júlia Dr.\n")
    assert "Szalai" not in redacted
    assert "[REDACTED_NAME]" in redacted


def test_dr_name_does_not_swallow_next_sentence_across_newlines():
    redacted = _regex_redact("Dr.Vadas\n\nKóros eltérés nem látszik.\n")
    assert "Vadas" not in redacted
    assert "Kóros eltérés nem látszik." in redacted


def test_doctor_stamp_ids_are_redacted():
    redacted = _regex_redact(
        "Beküldő orvos: Kovács Éva (EESZT: O41234)\n"
        "## Nagyné Kis Mária (azonosító: 200001)\n"
        "Szabó Pál (30001) Belgyógyász szakorvos\n"
        "Kertész Anna (A01234)\n"
        "Kis Piroska  O54321 adjunktus\n"
    )
    for leaked in ("O41234", "200001", "30001", "A01234", "O54321"):
        assert leaked not in redacted
    assert "[REDACTED_DOCTOR_ID]" in redacted


def test_company_ids_are_redacted():
    redacted = _regex_redact(
        "Székhely: 1051 Budapest. Cégjegyzékszám: 01-09-100001\nAdószám: 10000001-2-41\n"
    )
    assert "01-09-100001" not in redacted
    assert "10000001-2-41" not in redacted
    assert redacted.count("[REDACTED_COMPANY_ID]") == 2


def test_record_ids_are_redacted():
    redacted = _regex_redact(
        "Naplószám:\n\n00001234\n\nNaplósorszám: 900001234 diagnózis: J0690\n"
        "Ellátás: (1) 2026.01.15 10:00:00 990099999-2026-00012345\n"
    )
    for leaked in ("00001234", "900001234", "990099999-2026-00012345"):
        assert leaked not in redacted
    assert "[REDACTED_RECORD_ID]" in redacted


def test_all_caps_name_after_label_is_redacted():
    redacted = _regex_redact("NÉV: MINTA-HORVATH ARON\nTAJ: 123 456 789\n")
    assert "MINTA" not in redacted
    assert "ARON" not in redacted


def test_all_caps_name_before_reszere_is_redacted():
    redacted = _regex_redact(
        "CSOMAG MINTA-TESZT ELEK RÉSZERE IKTATOSZAM:50000001\n"
        "Készült Nagy-Kovács Péter részére.\n"
    )
    assert "MINTA" not in redacted
    assert "ELEK" not in redacted
    assert "Nagy-Kovács" not in redacted
    assert "50000001" not in redacted  # iktatószám is a RECORD_ID
    assert "CSOMAG" in redacted  # the item itself survives


def test_name_keyword_inside_word_does_not_fire():
    # "Megnevezés" contains "nev"; under (?i) the old pattern ate the header.
    redacted = _regex_redact("Megnevezés Eredmény Egység Referencia tartomány\n")
    assert redacted == "Megnevezés Eredmény Egység Referencia tartomány\n"


def test_record_labels_sorszam_and_certificate():
    redacted = _regex_redact(
        "Sorszám _: 1 2 3 4\nSorszám: 2019000001\n"
        "Ambulans lap szám: 10001/2021\n"
        "Védettségi igazolvány szám: V10000001\n"
    )
    for leaked in ("1 2 3 4", "2019000001", "10001/2021", "V10000001"):
        assert leaked not in redacted


def test_small_table_row_sorszam_survives():
    redacted = _regex_redact("| Sorszám: | 1 |\n| Sorszám: | 27 |\n")
    assert "| 1 |" in redacted
    assert "| 27 |" in redacted


def test_stamp_id_adjacent_to_name_is_redacted():
    from redactor import _find_ids_near_names, _find_regex_pii, _merge_spans, _redact

    text = (
        "Orvos    : (41234) Fehér Éva Dr.\n"
        "O76543 Dr. Vadas Olivér\n"
        "51234\n\ndr. Szirmai Dorka\n"
        + "lab eredmények referencia tartománya következik alább " * 3
        + "\nReferencia tartomány 12345 nincs név a közelben\n"
    )
    spans = _merge_spans(_find_regex_pii(text))
    spans = _merge_spans(spans + _find_ids_near_names(text, spans))
    redacted = _redact(text, spans)
    for leaked in ("41234", "O76543", "51234"):
        assert leaked not in redacted
    assert "12345" in redacted  # no name nearby: survives


def test_manual_redact_folds_accents_and_case(tmp_path):
    from redactor import manual_redact_folder

    md = tmp_path / "out.md"
    md.write_text(
        "LELET MINTA-HORVATH ARON RÉSZERE\nMinta-Horváth Áron aláírása\n",
        encoding="utf-8",
    )
    replacements, files = manual_redact_folder(str(tmp_path), "Minta-Horváth Áron")
    text = (tmp_path / "out.md").read_text(encoding="utf-8")
    assert files == 1
    assert "MINTA" not in text
    assert "Áron" not in text


def test_redact_filename_handles_all_caps():
    from redactor import redact_filename

    assert "SZALAI" not in redact_filename("SZALAI PETER - Lelet 2025-01-15.pdf")


def test_title_suffixed_and_alulirott_names_are_redacted():
    redacted = _regex_redact(
        # OCR-garbled signature block: NER misses it, the title anchors it
        "Minta Anna Zóa Dietetikus Nyilv.sz:100001\n"
        "Alulírott Nagyné Kiss Klára igazolom, hogy...\n"
    )
    assert "Minta" not in redacted
    assert "Zóa" not in redacted
    assert "Nagyné Kiss Klára" not in redacted


def test_lone_capitalized_word_before_title_survives():
    redacted = _regex_redact("Konzulens orvos aláírása\nVizsgáló orvos\n")
    assert redacted == "Konzulens orvos aláírása\nVizsgáló orvos\n"


def test_low_confidence_ner_spans_are_dropped():
    from redactor import _find_ner_pii

    class FakePipeline:
        def count_tokens(self, text):
            return len(text.split())

        def __call__(self, text):
            return [
                {"entity_group": "PER", "start": 0, "end": 4, "word": text[0:4], "score": 0.95},
                {"entity_group": "PER", "start": 5, "end": 9, "word": text[5:9], "score": 0.45},
            ]

    spans = _find_ner_pii("Alma Kört question", FakePipeline())
    assert any(s.score and s.score > 0.9 for s in spans)
    assert not any(s.score and s.score < 0.7 for s in spans)


def test_isolated_midword_ner_span_is_dropped_but_supported_kept():
    from redactor import PiiSpan, _drop_isolated_midword_spans

    text = "Gyógyszer: Aspirin, Mobiflex es Bori-Molnár Ádám"
    lone_mid = PiiSpan(20, 22, "NAME", "Mo", score=0.71)  # eats into Mobiflex
    frag_a = PiiSpan(32, 35, "NAME", "Kér", score=0.99)
    frag_b = PiiSpan(35, 48, "NAME", "i-Molnár Ádám", score=0.99)
    kept = _drop_isolated_midword_spans(text, [lone_mid, frag_a, frag_b], [])
    assert lone_mid not in kept
    assert frag_a in kept and frag_b in kept


def test_partial_word_ner_fragments_do_not_redact_medical_terms():
    from redactor import PiiSpan, _drop_isolated_midword_spans

    text = "Hemoglobin és Fvs teszt"
    spans = [
        PiiSpan(0, 3, "LOCATION", "Hem", score=0.93),
        PiiSpan(3, 6, "LOCATION", "ogl", score=0.97),
        PiiSpan(14, 15, "NAME", "F", score=0.93),
    ]

    assert _drop_isolated_midword_spans(text, spans, []) == []


def test_address_without_space_before_house_number_is_redacted():
    redacted = _regex_redact("Lakcím: Mintaváros, Próba út7")

    assert "Próba" not in redacted
    assert "út7" not in redacted
    assert "[REDACTED_ADDRESS]" in redacted


def test_inflected_location_is_redacted_through_hungarian_suffix():
    from redactor import PiiSpan, _drop_isolated_midword_spans, _redact

    text = "Nagyorgonásra utazott"
    spans = [
        PiiSpan(0, 8, "LOCATION", "Nagyorgo", score=0.98),
        PiiSpan(8, 11, "LOCATION", "nás", score=0.94),
    ]

    kept = _drop_isolated_midword_spans(text, spans, [])

    assert _redact(text, kept) == "[REDACTED_LOCATION] utazott"


def test_fragmented_multiword_name_expands_to_word_boundary():
    from redactor import PiiSpan, _drop_isolated_midword_spans, _redact

    text = "Pap Hajnal lelete"
    spans = [PiiSpan(0, 8, "NAME", "Pap Hajn", score=0.73)]

    kept = _drop_isolated_midword_spans(text, spans, [])

    assert _redact(text, kept) == "[REDACTED_NAME] lelete"


def test_repeated_full_width_table_note_is_kept_once():
    from redactor import _collapse_repeated_table_row_cells

    markdown = (
        "| Vizsgálat | Eredmény | Státusz |\n"
        "|---|---|---|\n"
        "| Ismételt mérés. | Ismételt mérés. | Ismételt mérés. |\n"
        "| Nátrium | 140 mmol/L | KÉSZ |\n"
    )

    collapsed = _collapse_repeated_table_row_cells(markdown)

    assert collapsed.count("Ismételt mérés.") == 1
    assert "|---|---|---|" in collapsed
    assert "| Nátrium | 140 mmol/L | KÉSZ |" in collapsed


def test_institution_codes_are_not_taj_redacted():
    # 9-digit NNGYK/NEAK institution codes can pass the TAJ checksum; they
    # identify the lab, not the patient, and must survive.
    redacted = _regex_redact("Laboratórium (NNGYK: 990099907, NEAK: 980199907)\n")
    assert "990099907" in redacted
    assert "980199907" in redacted
    assert "[REDACTED_TAJ]" not in redacted


def test_ner_chunking_runs_shifted_second_pass():
    from redactor import _find_ner_pii

    class RecordingPipeline:
        def __init__(self):
            self.calls = 0

        def count_tokens(self, text: str) -> int:
            return len(text.split())

        def __call__(self, text: str) -> list[dict]:
            self.calls += 1
            return []

    pipeline = RecordingPipeline()
    _find_ner_pii("word " * 400, pipeline)  # 2000 chars
    # stride 600: pass 1 covers offsets 0/600/1200/1800 (4 chunks),
    # pass 2 covers 300/900/1500 (3 chunks)
    assert pipeline.calls == 7


def test_process_pdfs_uniquifies_colliding_output_names(tmp_path, monkeypatch):
    import redactor
    from conftest import EmptyNerPipeline, FakeConverter

    monkeypatch.setattr(
        redactor, "build_docling_converter", lambda: FakeConverter("Beteg neve: Teszt Elek")
    )
    monkeypatch.setattr(redactor, "load_ner_model", lambda: EmptyNerPipeline())

    # Same date, no doc-type suffix: both stems redact to the same base name.
    for stem in ("Szalai Péter 2025-01-15", "Berta Anna 2025-01-15"):
        (tmp_path / f"{stem}.pdf").write_bytes(b"%PDF-1.4\n")

    out_dir = tmp_path / "out"
    redactor.process_pdfs(
        [str(p) for p in sorted(tmp_path.glob("*.pdf"))],
        str(out_dir),
    )

    assert {p.name for p in out_dir.glob("*.md")} == {
        "[REDACTED_NAME] 2025-01-15.md",
        "[REDACTED_NAME] 2025-01-15 (2).md",
    }


def _redact_text(markdown, tmp_path):
    from conftest import EmptyNerPipeline, FakeConverter

    pdf_path = tmp_path / "lelet.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")
    return process_file(str(pdf_path), EmptyNerPipeline(), FakeConverter(markdown))


def test_value_above_its_caption_is_redacted(tmp_path):
    redacted = _redact_text(
        """
Teszt Elek

## Beteg neve

123 456 789

TAJ szam:

- 1980. 01. 02.

Szuletesi datum

55 001/2021

## Naploszam
""",
        tmp_path,
    )

    for value in ("Teszt Elek", "123 456 789", "1980. 01. 02", "55 001/2021"):
        assert value not in redacted, redacted
    for caption in ("Beteg neve", "TAJ szam", "Szuletesi datum", "Naploszam"):
        assert caption in redacted, redacted


def test_line_below_with_its_own_value_is_not_a_caption(tmp_path):
    # The exam date stays: the birth label below it belongs to the next date.
    redacted = _redact_text(
        """
2026. 07. 05.

Szuletesi datum: 1980. 01. 02.

Vizsgalat datuma: 2026. 03. 04.

Szuletesi datum

9 kg testsuly

Sorszam
""",
        tmp_path,
    )

    assert "2026. 07. 05" in redacted, redacted
    assert "1980. 01. 02" not in redacted, redacted
    # A different label on the date's own line wins over a caption below it.
    assert "2026. 03. 04" in redacted, redacted
    # Too few digits for a record number: table row numbers must survive.
    assert "9 kg testsuly" in redacted, redacted


# --- Where a value ends ---


def _rules(text: str) -> str:
    from redactor import _find_all_pii, _redact

    return _redact(text, _find_all_pii(text).spans)


@pytest.fixture(scope="module")
def ner_redact():
    """The whole chain with the real name model."""
    from redactor import _find_all_pii, _find_ner_pii, _redact, load_ner_model

    try:
        nlp = load_ner_model()
    except FileNotFoundError:
        pytest.skip("the name model is not on this computer")
    return lambda text: _redact(text, _find_all_pii(text, _find_ner_pii(text, nlp)).spans)


PATIENT_BOX = (
    "Beteg neve: Teszt Elek Lakcím: 8412 Mintaváros, Harang utca 5. "
    "Telefon: 06 30 123 4567 Mintavétel: 2026.10.14."
)
PATIENT_BOX_REDACTED = (
    "Beteg neve: [REDACTED_NAME] Lakcím: [REDACTED_ADDRESS]. "
    "Telefon: [REDACTED_PHONE] Mintavétel: 2026.10.14."
)
MOTHER = "Beteg neve:\n\nKertész Emese\n\nAnyja neve: Balogh Ilona\n"
MOTHER_REDACTED = "Beteg neve:\n\n[REDACTED_NAME]\n\nAnyja neve: [REDACTED_NAME]\n"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Beteg neve: Teszt Elek\nLakcím: x", "Beteg neve: [REDACTED_NAME]\nLakcím: x"),
        (MOTHER, MOTHER_REDACTED),
        (PATIENT_BOX, PATIENT_BOX_REDACTED),
        ("NÉV: TESZT ELEK LAKCÍM: x", "NÉV: [REDACTED_NAME] LAKCÍM: x"),
        ("LAKCÍM TESZT ELEK ORVOS", "LAKCÍM [REDACTED_NAME] ORVOS"),
        ("Dr. Teszt Elek: panaszmentes", "Dr. [REDACTED_NAME]: panaszmentes"),
        ("Dr. Teszt\u00a0Elek\nLelet", "Dr. [REDACTED_NAME]\nLelet"),
        ("30/123-4567\nMintavétel", "[REDACTED_PHONE]\nMintavétel"),
        ("30/123-4567 Panasz", "[REDACTED_PHONE] Panasz"),
        ("2026 Október", "2026 Október"),
        ("Harang utca 5\n2026.10.14.", "[REDACTED_ADDRESS]\n2026.10.14."),
        ("Harang utca 5. 2026.10.14", "[REDACTED_ADDRESS]. 2026.10.14"),
        ("2028-06-30-123-45", "2028-06-30-123-45"),
        # A number with a fixed shape may wrap: half of it must not leak.
        ("06 30\n123\n4567", "[REDACTED_PHONE]"),
        ("123\n456\n788", "[REDACTED_TAJ]"),
    ],
)
def test_a_value_ends_before_the_next_label_line_or_date(text, expected):
    assert _rules(text) == expected


@pytest.mark.parametrize("number", ["5", "18", "12-14", "5. 3", "12/3", "12/A", "12/3/B"])
def test_the_whole_house_number_goes(number):
    assert _rules(f"Harang utca {number}, x") == "[REDACTED_ADDRESS], x"


@pytest.mark.parametrize(
    "text, expected",
    [(MOTHER, MOTHER_REDACTED), (PATIENT_BOX, PATIENT_BOX_REDACTED)],
)
def test_labels_stay_with_the_real_name_model(ner_redact, text, expected):
    assert ner_redact(text) == expected


def test_one_name_gives_one_placeholder_with_the_real_name_model(ner_redact):
    for text in ("Kertész Emese lelete", "A mintát Balogh Ilona vette le."):
        redacted = ner_redact(text)
        assert redacted.count("[REDACTED_") == 1, redacted


def test_pieces_of_one_value_join_and_count_once():
    from redactor import PiiSpan, _find_all_pii, _label_count_dict, _merge_spans, _redact

    text = "vette: Teszt Elek, 123"
    pieces = [PiiSpan(7, 10, "NAME", "Tes"), PiiSpan(10, 17, "NAME", "zt Elek")]
    found = _find_all_pii(text, pieces)

    assert _redact(text, found.spans) == "vette: [REDACTED_NAME], 123"
    assert _label_count_dict(found.spans) == {"NAME": 1}
    # Two values of two types stay two values.
    pieces[1].label = "LOCATION"
    assert len(_merge_spans(pieces)) == 2


@pytest.mark.parametrize("ending", ["kel", "né", "et", "nek", "é"])
def test_ending_of_a_name_hit_goes_with_it(ending):
    from redactor import PiiSpan, _drop_isolated_midword_spans, _redact

    text = f"Elek{ending} volt"
    kept = _drop_isolated_midword_spans(text, [PiiSpan(0, 4, "NAME", "Elek", score=0.9)], [])
    assert _redact(text, kept) == "[REDACTED_NAME] volt"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("## Hársfalvi Szent Anna Kórház", "## [REDACTED_ORG]"),
        ("A Mintavárosi Klinikán", "A [REDACTED_ORG]"),
        ("Hársfalvi Szent Anna Kórháza", "[REDACTED_ORG]"),
        ("Beküldő Klinika: x", "Beküldő Klinika: x"),
        ("a kórház, A kórház, Az Egyetem", "a kórház, A kórház, Az Egyetem"),
        ("Kórházi zárójelentés", "Kórházi zárójelentés"),
    ],
)
def test_institution_names(text, expected):
    assert _rules(text) == expected


# --- File names ---


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Teszt_Elek_123456788_lelet", "[REDACTED_NAME]_[REDACTED_TAJ]_lelet"),
        (
            "2026-01-15 - Teszt Elek 06 30 123 4567 - Naplószám 12345 - Vizsgálat",
            "2026-01-15 - [REDACTED_NAME] [REDACTED_PHONE]"
            " - Naplószám [REDACTED_RECORD_ID] - Vizsgálat",
        ),
        ("2026-01-15_teszt_elek@example.com_lelet", "2026-01-15_[REDACTED_EMAIL]_lelet"),
        ("2028_06_30_12345", "2028_06_30_12345"),
        ("Teszt_Elek_szül_1980_01_02", "[REDACTED_NAME]_szül_[REDACTED_DOB]"),
        ("lelet 82/234 - 567".replace("/", " "), "lelet 82 234 - 567"),
    ],
)
def test_file_name_goes_through_the_text_rules(name, expected):
    from redactor import redact_filename

    assert redact_filename(f"{name}.pdf") == expected


# --- Manual redaction ---


def _manual(tmp_path, value, text, label="NAME"):
    from redactor import manual_redact_folder

    (tmp_path / "out.md").write_text(text, encoding="utf-8")
    manual_redact_folder(str(tmp_path), value, label)
    return (tmp_path / "out.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "value, label, text, expected",
    [
        ("Kis Pál", "NAME", "kismedence kisebb a kis pálya", "kismedence kisebb a kis pálya"),
        ("Kis Pál", "NAME", "KIS-PAL, Pál Kis, KisPál", ", ".join(["[REDACTED_NAME]"] * 3)),
        ("Kis Pál", "NAME", "Kis Pállal Pálnak kis", "[REDACTED_NAME] [REDACTED_NAME] kis"),
        ("Kis Pál", "NAME", "Pál kisujja ép", "[REDACTED_NAME] kisujja ép"),
        ("Kis Pál", "NAME", "DrKis Pálékét", "Dr[REDACTED_NAME]"),
        ("Kis Pál Ede", "NAME", "Pál Ede", "[REDACTED_NAME]"),
        ("Kovács", "NAME", "kováccsal Kovácsné", "[REDACTED_NAME] [REDACTED_NAME]"),
        ("Teszt K.", "NAME", "K 4.2", "K 4.2"),
        ("Elek", "NAME", "elek telek", "[REDACTED_NAME] telek"),
        ("Kis", "NAME", "Kis kis", "[REDACTED_NAME] kis"),
        ("123 456 788", "TAJ", "123 45 456 / 788", "123 45 456 / 788"),
        ("123 456 788", "TAJ", "123-456-788 123456788", "[REDACTED_TAJ] [REDACTED_TAJ]"),
        ("123456788", "TAJ", "123 456 788", "[REDACTED_TAJ]"),
        ("123 456 788", "TAJ", "9123 456 788 123 456 7889", "9123 456 788 123 456 7889"),
        ("Harang utca 5", "ADDRESS", "Harang utca 55", "Harang utca 55"),
        ("Minta", "CUSTOM", "MINTA mintavétel", "[REDACTED_CUSTOM] mintavétel"),
        # A placeholder of an earlier run stays whole.
        ("Name", "CUSTOM", "[REDACTED_NAME]", "[REDACTED_NAME]"),
        ("...", "NAME", "a.b", "a.b"),
    ],
)
def test_manual_redaction(tmp_path, value, label, text, expected):
    assert _manual(tmp_path, value, text, label) == expected


def test_manual_dry_run_counts_and_changes_nothing(tmp_path):
    from redactor import manual_redact_folder

    (tmp_path / "Teszt Elek.md").write_text("Teszt Elek, Teszt Elek", encoding="utf-8")
    (tmp_path / "other.md").write_text("x", encoding="utf-8")

    counted = manual_redact_folder(str(tmp_path), "Teszt Elek", dry_run=True)
    assert counted == (3, 1)  # two in the text, one in the file name
    assert (tmp_path / "Teszt Elek.md").read_text(encoding="utf-8") == "Teszt Elek, Teszt Elek"

    assert manual_redact_folder(str(tmp_path), "Teszt Elek") == counted
    assert {p.name for p in tmp_path.iterdir()} == {"[REDACTED_NAME].md", "other.md"}


def test_manual_rename_never_overwrites(tmp_path):
    from redactor import manual_redact_folder

    (tmp_path / "Teszt Elek lelet.md").write_text("one", encoding="utf-8")
    (tmp_path / "TESZT-ELEK lelet.md").write_text("two", encoding="utf-8")
    manual_redact_folder(str(tmp_path), "Teszt Elek")

    files = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.iterdir()}
    assert set(files) == {"[REDACTED_NAME] lelet.md", "[REDACTED_NAME] lelet (2).md"}
    assert set(files.values()) == {"one", "two"}


def test_a_stopped_write_leaves_the_old_file(tmp_path, monkeypatch):
    import redactor

    target = tmp_path / "out.md"
    target.write_text("old", encoding="utf-8")

    def stop(*_args):
        raise OSError("stopped")

    monkeypatch.setattr(redactor.os, "replace", stop)
    with pytest.raises(OSError):
        redactor._write_output(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]


# --- Interfaces ---


def test_pdf_files(tmp_path):
    from redactor import pdf_files

    for name in ("b.PDF", "a.pdf", "note.txt"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "folder.pdf").mkdir()

    assert pdf_files(tmp_path) == [str(tmp_path / "a.pdf"), str(tmp_path / "b.PDF")]
    assert pdf_files(str(tmp_path / "b.PDF")) == [str(tmp_path / "b.PDF")]
    assert pdf_files(tmp_path / "note.txt") == []
    assert pdf_files(tmp_path / "missing.pdf") == []


def test_pdf_files_of_a_folder_that_may_not_be_read(tmp_path, monkeypatch):
    # The window then answers that there is no new PDF file.
    from redactor import pdf_files

    def refuse(_path):
        raise PermissionError("no access")

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert pdf_files(tmp_path) == []


def test_unknown_type_has_no_placeholder():
    from redactor import placeholder

    assert placeholder("CUSTOM") == "[REDACTED_CUSTOM]"
    with pytest.raises(ValueError):
        placeholder("SOMETHING")


# --- Labels ---


@pytest.mark.parametrize(
    "text, expected",
    [
        ("TAJ: 123 456 789", "TAJ: [REDACTED_TAJ]"),  # wrong checksum
        ("taj 123456789", "taj [REDACTED_TAJ]"),
        ("123 456 789\nTAJ\n", "[REDACTED_TAJ]\nTAJ\n"),
        ("SZTAJ: 123 456 789", "SZTAJ: 123 456 789"),
        ("táj 123 456 789", "táj 123 456 789"),
        ("TAJ: 123 456 789, NNGYK: 990099907", "TAJ: [REDACTED_TAJ], NNGYK: 990099907"),
        ("TAJ: 123 456 789, NEAK: 980199907", "TAJ: [REDACTED_TAJ], NEAK: 980199907"),
    ],
)
def test_bare_taj_is_a_label(text, expected):
    assert _regex_redact(text) == expected


@pytest.mark.parametrize(
    "label",
    [
        "Telefonszám", "TELEFONSZAM", "Mobil", "Mobilszám", "Irányítószám", "Születés",
        "Szuletes", "Lakóhely", "Állandó", "Tartózkodási", "Foglalkozás",
    ],
)
def test_the_label_after_a_name_stays(label):
    name = "TESZT ELEK" if label.isupper() else "Teszt Elek"
    assert _regex_redact(f"Beteg neve: {name} {label}: x") == (
        f"Beteg neve: [REDACTED_NAME] {label}: x"
    )


def test_phone_label_after_a_name_stays():
    assert _regex_redact("Beteg neve: Teszt Elek Telefonszám: 06 30 123 4567") == (
        "Beteg neve: [REDACTED_NAME] Telefonszám: [REDACTED_PHONE]"
    )


# --- Limits of the rules: what must stay, and what must still go ---


@pytest.mark.parametrize(
    "text",
    [
        "Diagnózis: Pneumonia. Kórházba utaltuk.",
        "COPD - Kórházba",
        "DIABETES MELLITUS. KÓRHÁZBA",
        "Beteg Kórházban feküdt",
        "Kontroll Klinikán",
        "Augmentin Gyógyszertárból",
        "1500\nLeukocyta",
        "2026 Július 14",
        "0,06 82 123 456",
        "06/30/2026 10:15",
        "IMG_20280630_123456",
        "Scan20280630123456",
        "2028 06 30 12345 lelet",
        "sorszám 2026-10-14",
        "Sorszám: 2026.10.14. 10:15",
        "Sorszám 2026-10-14 10:15",
        "Harang utca\n2026.10.14.",
        "Név: Teszt\nLakcím\n",
    ],
)
def test_clinical_text_and_dates_stay(text):
    assert _rules(text) == text


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Hársfalvi Kórház", "[REDACTED_ORG]"),
        ("Kardiológiai Klinika", "[REDACTED_ORG]"),
        ("Szt. Anna Kórház", "[REDACTED_ORG]"),
        ("Beteg neve: Teszt Július", "Beteg neve: [REDACTED_NAME]"),
        ("Dr. Teszt Julius 2026.10.14", "Dr. [REDACTED_NAME] 2026.10.14"),
        ("Dr. Teszt Július 45 éves", "Dr. [REDACTED_NAME] 45 éves"),
        ("Dr. Teszt Elek Július 14.", "Dr. [REDACTED_NAME] Július 14."),
        ("2040 Budaörs", "[REDACTED_ADDRESS]"),
        ("Kelt 2026\n06 30 123 4567", "Kelt 2026\n[REDACTED_PHONE]"),
        ("Tel: 0630/123-4567", "Tel: [REDACTED_PHONE]"),
        ("Tel: (06 30) 123 4567", "Tel: [REDACTED_PHONE]"),
        ("Tel: +36 (30) 123-4567", "Tel: [REDACTED_PHONE]"),
        # One line break inside a value, only where the rest is sure.
        ("Beteg neve: Dr.\nTeszt Elek\nNem: x", "Beteg neve: [REDACTED_NAME]\nNem: x"),
        ("Név: Özv.\nTeszt Elekné\nNem: x", "Név: [REDACTED_NAME]\nNem: x"),
        ("Név:\nTeszt\nElek\nLakcím: x", "Név:\n[REDACTED_NAME]\nLakcím: x"),
        ("Név: Teszt Elek\nPanasz\nx", "Név: [REDACTED_NAME]\nPanasz\nx"),
        ("Név: Teszt-\nMinta Elek", "Név: [REDACTED_NAME]"),
        ("Teszt-\nMinta Elek\nBeteg neve", "[REDACTED_NAME]\nBeteg neve"),
        ("| Név | Teszt-\nMinta Elek | x |", "| Név | [REDACTED_NAME] | x |"),
        ("Harang\nutca 5.", "[REDACTED_ADDRESS]."),
        ("Harang utca\n5.\nx", "[REDACTED_ADDRESS].\nx"),
        ("Lakcím: 8412\nMintaváros", "Lakcím: [REDACTED_ADDRESS]"),
        ("Harang utca 12345/2 hrsz.", "[REDACTED_ADDRESS] hrsz."),
    ],
)
def test_personal_data_goes_in_all_its_forms(text, expected):
    assert _rules(text) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Teszt Elek 2026 Labor", "[REDACTED_NAME] 2026 Labor"),
        ("2026 Július Labor", "2026 Július Labor"),
        (
            "Teszt Elek szül. 1980.01.02 vizsgálat 2026.10.14",
            "[REDACTED_NAME] szül. [REDACTED_DOB] vizsgálat 2026.10.14",
        ),
        ("sorszám_2026_10_14", "sorszám_2026_10_14"),
        ("IMG_20280630_123456", "IMG_20280630_123456"),
    ],
)
def test_years_and_dates_stay_in_a_file_name(name, expected):
    from redactor import redact_filename

    assert redact_filename(f"{name}.pdf") == expected


PHONE_FORMS = (
    "06 30 123 4567", "+36301234567", "0630/123-4567", "(06 30) 123 4567", "0036 30 123 4567",
)


@pytest.mark.parametrize("typed", PHONE_FORMS)
def test_manual_phone_number_finds_every_form(tmp_path, typed):
    text = "; ".join(PHONE_FORMS)
    redacted = _manual(tmp_path, typed, f"{text}; 1{PHONE_FORMS[1][1:]}", "PHONE")
    assert redacted == "; ".join(["[REDACTED_PHONE]"] * len(PHONE_FORMS)) + "; 136301234567"


def test_overlapping_hits_of_two_types_keep_the_whole_name():
    from redactor import PiiSpan, _find_all_pii, _redact

    text = "A beteg Hársfalvi Kertész Emesének kontroll"
    hits = [
        PiiSpan(8, 25, "LOCATION", text[8:25], 0.9),
        PiiSpan(18, 29, "NAME", text[18:29], 0.9),
    ]
    redacted = _redact(text, _find_all_pii(text, hits).spans)
    assert redacted == "A beteg [REDACTED_LOCATION] kontroll"


@pytest.mark.parametrize(
    "text",
    [
        "név" + " " * 10_000,
        "név:" + "\n" * 10_000,
        "Teszt" + "." * 10_000,
        "Teszt" + "-" * 10_000,
        "Teszt Elek" + " " * 10_000,
        "Teszt-" * 2_000,
        "név dr. " * 1_500,
        "1" * 10_000,
        "06 " * 4_000,
        "A" * 10_000,
        "a." * 5_000,
        ("| Név" + " " * 600 + "| 12" + " " * 600 + "|\n") * 10,
        "Dr. Teszt Elek 41234\n" * 500,
        "Szül.: 1980.01.02 " + "Mintavétel 2026.10.14 141 " * 400,
        "UBG NORM NEG LEU " * 600,
        "Lakcím: 8412 " + "Minta " * 1_600,
        "Naplószám: " + "A1-" * 3_000,
        "Azonosító " * 1_500,
        "TAJ: " + "1|" * 5_000,
        "Harang utca 5. " + "2. em. " * 1_500,
        "| Mintasejt | 4 | " * 800,
    ],
    ids=lambda text: repr(text[:12]),
)
def test_no_rule_gets_stuck_on_a_long_run(text):
    from time import perf_counter

    start = perf_counter()
    _rules(text)
    assert perf_counter() - start < 3  # takes about 0.1 s


# --- Two runs of one session ---


def test_a_later_run_keeps_the_output_of_another_file(tmp_path, monkeypatch):
    import redactor
    from conftest import EmptyNerPipeline, FakeConverter

    monkeypatch.setattr(redactor, "load_ner_model", EmptyNerPipeline)
    first, second = tmp_path / "Minta Anna lelet.pdf", tmp_path / "Teszt Elek lelet.pdf"
    for pdf in (first, second):
        pdf.write_bytes(b"%PDF-1.4\n")
    out = tmp_path / "out"
    written: dict[str, str] = {}

    def run(pdf, text):
        monkeypatch.setattr(redactor, "build_docling_converter", lambda: FakeConverter(text))
        redactor.process_pdfs([str(pdf)], str(out), written=written)
        return {p.name: p.read_text(encoding="utf-8") for p in out.iterdir()}

    name = "[REDACTED_NAME] lelet"
    assert run(second, "two") == {f"{name}.md": "two"}
    assert run(first, "one") == {f"{name}.md": "two", f"{name} (2).md": "one"}
    # Each file writes over its own output.
    assert run(second, "new two") == {f"{name}.md": "new two", f"{name} (2).md": "one"}
    assert run(first, "new one") == {f"{name}.md": "new two", f"{name} (2).md": "new one"}
    assert written == {
        str(out / f"{name}.md").casefold(): str(second),
        str(out / f"{name} (2).md").casefold(): str(first),
    }


def test_a_later_run_leaves_a_file_alone_that_manual_redaction_renamed(tmp_path, monkeypatch):
    import redactor
    from conftest import EmptyNerPipeline, FakeConverter

    monkeypatch.setattr(redactor, "build_docling_converter", lambda: FakeConverter("Lelet"))
    monkeypatch.setattr(redactor, "load_ner_model", EmptyNerPipeline)
    out = tmp_path / "ki"
    first, second = tmp_path / "lelet Kis.pdf", tmp_path / "lelet Balogh Ilona.pdf"
    for pdf in (first, second):
        pdf.write_bytes(b"%PDF-1.4\n")
    written: dict[str, str] = {}
    redactor.process_pdfs([str(first)], str(out), written=written)
    redactor.manual_redact_folder(str(out), "Kis", written=written)
    renamed = out / "lelet [REDACTED_NAME].md"
    assert [path.name for path in out.iterdir()] == [renamed.name]
    renamed.write_text("the first file", encoding="utf-8")
    redactor.process_pdfs([str(second)], str(out), written=written)
    assert renamed.read_text(encoding="utf-8") == "the first file"
    assert (out / "lelet [REDACTED_NAME] (2).md").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Tel.: (1) 555-0123 Fax: (1) 555-0199",
            "Tel.: [REDACTED_PHONE] Fax: [REDACTED_PHONE]",
        ),
        ("Tel.:06-1-555-\n\n0123 Fax: 06-1-555-0199", "Tel.:[REDACTED_PHONE] Fax: [REDACTED_PHONE]"),
        ("Telefon: 82 555 012\n2026.10.14.", "Telefon: [REDACTED_PHONE]\n2026.10.14."),
        ("Telefonszám: 30 555 0123", "Telefonszám: [REDACTED_PHONE]"),
        # No label, or no phone number after it.
        ("Kreatinin (1) 120-1400", "Kreatinin (1) 120-1400"),
        ("Tel.: 2026.10.14. 10:15", "Tel.: 2026.10.14. 10:15"),
    ],
)
def test_phone_after_a_label_needs_no_prefix(text, expected):
    assert _rules(text) == expected


# --- Layouts of real forms, with invented values ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The colon can stand alone on the line of the value.
        ("Születési dátum\n\n: 1980.01.02\n", "Születési dátum\n\n: [REDACTED_DOB]\n"),
        # All values first, all labels below them: the oldest date is the birth date.
        (
            "Teszt\n\n1980.01.02\n\n2026.10.14  08:00\n\nSzületési idő:\n\nLakcím:\n\nMintavétel:\n\n2026.10.15\n",
            "Teszt\n\n[REDACTED_DOB]\n\n2026.10.14  08:00\n\nSzületési idő:\n\nLakcím:\n\nMintavétel:\n\n2026.10.15\n",
        ),
        # The label of the examination is nearer than the birth word.
        (
            "Születési idő:\n\n1980.01.02.\n\nVizsgálat dátuma:\n\n2026.10.14.\n",
            "Születési idő:\n\n[REDACTED_DOB].\n\nVizsgálat dátuma:\n\n2026.10.14.\n",
        ),
        (
            "Szül.: 1980.01.02 Mintavétel ideje ___: 2026-10-14 07:52",
            "Szül.: [REDACTED_DOB] Mintavétel ideje ___: 2026-10-14 07:52",
        ),
        # The birth date again, with no label.
        (
            "Született: 1980. január 2. Lelet. " + "Ép. " * 30 + "1980.01.02",
            "Született: [REDACTED_DOB]. Lelet. " + "Ép. " * 30 + "[REDACTED_DOB]",
        ),
        # No birth label, or an empty one: each examination date stays.
        ("Kontroll: 2019.05.06, 2026.10.14", "Kontroll: 2019.05.06, 2026.10.14"),
        ("Születési idő:\n\n\nVizsgálat: 2026.10.12, 2026.10.14", "Születési idő:\n\n\nVizsgálat: 2026.10.12, 2026.10.14"),
        ("Publikáló:\n\nPublisher:\n\nO41234\n", "Publikáló:\n\nPublisher:\n\n[REDACTED_DOCTOR_ID]\n"),
        ("Név: Teszt -Minta Elek            Sorszám: 12", "Név: [REDACTED_NAME]            Sorszám: 12"),
        ("Tel .: 06-82-555-012,/ 82-555-013; 82-555-014 /12", "Tel .: [REDACTED_PHONE],/ [REDACTED_PHONE]; [REDACTED_PHONE] /12"),
        ("Lakcím\n\n: 8412 MINTAVÁROS Harang 20\n", "Lakcím\n\n: [REDACTED_ADDRESS]\n"),
        ("Lakcím: 8412 Mintaváros Mintavétel 2026.10.14", "Lakcím: [REDACTED_ADDRESS] Mintavétel 2026.10.14"),
        ("Harang u. 3, Harang út.7, Harang krt. 5", "[REDACTED_ADDRESS], [REDACTED_ADDRESS], [REDACTED_ADDRESS]"),
        ("Minta Vármegyei Kórház Labor", "[REDACTED_ORG] Labor"),
        ("Minta Városi Gyermekkórház", "[REDACTED_ORG]"),
        ("Rendelésazonosító\n\n: 1234567890\n", "Rendelésazonosító\n\n: [REDACTED_RECORD_ID]\n"),
        ("AB01234567\n\nAzonosító:\n", "[REDACTED_RECORD_ID]\n\nAzonosító:\n"),
        ("Azonosító: AB01234567", "Azonosító: [REDACTED_RECORD_ID]"),
        ("ID:\n\n202612345678901234567\n", "ID:\n\n[REDACTED_RECORD_ID]\n"),
        ("GTIN: 05412345678901", "GTIN: 05412345678901"),
    ],
)
def test_layouts_of_real_forms(text, expected):
    assert _rules(text) == expected


class _NamesInNormalLetters:
    """Knows one name, and only in normal letters, as the real model does."""

    def count_tokens(self, text: str) -> int:
        return 1

    def __call__(self, text: str) -> list[dict]:
        at = text.find("Teszt-Minta Elek")
        if at < 0:
            return []
        end = at + len("Teszt-Minta Elek")
        return [dict(entity_group="PER", start=at, end=end, word=text[at:end], score=0.99)]


def test_a_name_in_capitals_is_read_again_in_normal_letters():
    from redactor import _find_ner_pii

    spans = _find_ner_pii("## TESZT-MINTA ELEK\n\nLEU NEG", _NamesInNormalLetters())
    assert [(s.label, s.text) for s in spans] == [("NAME", "TESZT-MINTA ELEK")]


def test_the_real_model_tells_names_in_capitals_from_other_words():
    from medical_redactor_onnx.paths import hubert_ner_dir
    from redactor import _find_ner_pii, load_ner_model

    try:
        hubert_ner_dir(require=True)
    except FileNotFoundError:
        pytest.skip("the name model files are not here")
    text = "## KERTÉSZ EMESE\n\nUBG NORM, NIT NEG\n\nMINTACOR RETARD"
    names = [s.text for s in _find_ner_pii(text, load_ner_model()) if s.label == "NAME"]
    assert "KERTÉSZ EMESE" in names
    assert not {"UBG NORM", "NIT NEG", "MINTACOR RETARD"} & set(names)


def test_medical_words_are_no_names_and_a_code_above_a_town_goes():
    from redactor import PiiSpan, _find_all_pii, _redact

    text = "Candida albicans\n\n8412\n\nMintaváros"
    found = [PiiSpan(0, 7, "NAME", "Candida"), PiiSpan(24, 34, "LOCATION", "Mintaváros")]
    spans = _find_all_pii(text, found).spans
    assert _redact(text, spans) == "Candida albicans\n\n[REDACTED_ADDRESS]\n\n[REDACTED_LOCATION]"


# --- Many forms of the same value, from invented papers of all kinds ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # dates of birth in other forms
        ("Születési idő: 1980. 1. 2.", "Születési idő: [REDACTED_DOB]."),
        ("Születési ideje: 1980.01.02", "Születési ideje: [REDACTED_DOB]"),
        ("Született: 1980. jan. 2.", "Született: [REDACTED_DOB]."),
        ("Szül.: 1980. I. 2.", "Szül.: [REDACTED_DOB]."),
        ("Születési dátum (ÉÉÉÉHHNN): 19800102", "Születési dátum (ÉÉÉÉHHNN): [REDACTED_DOB]"),
        ("DOB: 02/01/1980   Sex: F", "DOB: [REDACTED_DOB]   Sex: F"),
        ("Geburtsdatum: 02.01.1980", "Geburtsdatum: [REDACTED_DOB]"),
        ("(sz: 1980.01.02., férfi", "(sz: [REDACTED_DOB]., férfi"),
        ("szül. 1980 év 1 hó 2 nap", "szül. [REDACTED_DOB] nap"),
        # dates that stay
        (
            "Szül.: 1980.01.02 Felv.: 2020.01.14 Elb.: 2020.01.16",
            "Szül.: [REDACTED_DOB] Felv.: 2020.01.14 Elb.: 2020.01.16",
        ),
        (
            "born on 2 January 1980. Admitted 4 January 2023",
            "born on [REDACTED_DOB]. Admitted 4 January 2023",
        ),
        ("Szülés várható ideje: 2024.07.08", "Szülés várható ideje: 2024.07.08"),
        (
            "Élő fiú született.\nElőző műtét: 2017.04.05\nSzülés: 2024.02.03",
            "Élő fiú született.\nElőző műtét: 2017.04.05\nSzülés: 2024.02.03",
        ),
        ("02.01.2023 Labor", "02.01.2023 Labor"),
        # the end of an address
        ("Harang utca 11. II/4.", "[REDACTED_ADDRESS]."),
        ("Harang tér 5. IV. em. 13.", "[REDACTED_ADDRESS]."),
        ("Harang utca 8. fszt. 2.", "[REDACTED_ADDRESS]."),
        ("Harang út 9-11. C. lph. 2/6.", "[REDACTED_ADDRESS]."),
        ("Harang E. u. 2.", "[REDACTED_ADDRESS]."),
        ("8412 MINTAVÁROS, HARANG ÚT 28.", "[REDACTED_ADDRESS]."),
        ("Lakcím: H-8412 Mintaváros, Harang 20/B", "Lakcím: [REDACTED_ADDRESS]"),
        # no addresses
        ("Műtét u. 3 nappal láztalan", "Műtét u. 3 nappal láztalan"),
        ("Az oltási sor 3 oltásból áll", "Az oltási sor 3 oltásból áll"),
        # phones
        ("+36 30 5550 123, 0630 5550 123", "[REDACTED_PHONE], [REDACTED_PHONE]"),
        ("Telefonos elérhetőség: 36-30-5550-123", "Telefonos elérhetőség: [REDACTED_PHONE]"),
        ("06.12.2023 10:30:15", "06.12.2023 10:30:15"),
        # TAJ, misread or with one digit too many
        ("TAJ : O12 34l 688 Anyja", "TAJ : [REDACTED_TAJ] Anyja"),
        ("TAJ: | 1|2|3|4|5|6|7|8|8 |", "TAJ: | [REDACTED_TAJ] |"),
        ("TAJ: 0123456781", "TAJ: [REDACTED_TAJ]"),
        # numbers of papers and people
        ("**Törzsszám:** 2022/118834 2022.11.03", "**Törzsszám:** [REDACTED_RECORD_ID] 2022.11.03"),
        ("Ambuláns napló: 26-ABC-3071 2026.09.02.", "Ambuláns napló: [REDACTED_RECORD_ID] 2026.09.02."),
        ("Sorszám \\_\\_: 1 2 3 4", "Sorszám \\_\\_: [REDACTED_RECORD_ID]"),
        ("Naplósorsz....... : 12345678", "Naplósorsz....... : [REDACTED_RECORD_ID]"),
        ("Páciens azonosító: P-771234", "Páciens azonosító: [REDACTED_RECORD_ID]"),
        ("Útlevél szám / Passport number: AB0012345", "Útlevél szám / Passport number: [REDACTED_RECORD_ID]"),
        (
            "UH-26-01234\nVizsgálati szám\n\n2026. február 25.",
            "[REDACTED_RECORD_ID]\nVizsgálati szám\n\n2026. február 25.",
        ),
        ("Gyártási azonosító: LT20240112", "Gyártási azonosító: LT20240112"),
        ("Intézmény azonosító: 123456789", "Intézmény azonosító: 123456789"),
        # doctors
        ("(Orvos) O41234 | BNO: O8000", "(Orvos) [REDACTED_DOCTOR_ID] | BNO: O8000"),
        ("P.H. 41234, pecsét: 41235", "P.H. [REDACTED_DOCTOR_ID], pecsét: [REDACTED_DOCTOR_ID]"),
        ("SNOMED: M87270\nDr. Teszt Elek", "SNOMED: M87270\nDr. [REDACTED_NAME]"),
        # the same person again, with no label
        ("Név: Teszt Elek\nElek láztalan.", "Név: [REDACTED_NAME]\n[REDACTED_NAME] láztalan."),
        ("Név: Teszt Elek\n## TESZT ELEK", "Név: [REDACTED_NAME]\n## [REDACTED_NAME]"),
    ],
)
def test_forms_of_values(text, expected):
    from redactor import _find_all_pii, _redact

    assert _redact(text, _find_all_pii(text).spans) == expected


@pytest.mark.parametrize(
    ("text", "found", "expected"),
    [
        # A birth date directly after the name of the patient needs no label.
        (
            "Teszt Elek (1980.01.02)\nLelet 2024.01.01",
            [("Teszt Elek", "NAME")],
            "[REDACTED_NAME] ([REDACTED_DOB])\nLelet 2024.01.01",
        ),
        (
            "Dr. Teszt Elek 2010.01.02\nLelet 2024.01.01",
            [("Teszt Elek", "NAME")],
            "Dr. [REDACTED_NAME] 2010.01.02\nLelet 2024.01.01",
        ),
        (
            "Teszt Elek (1980.01.02, férfi)",
            [("Teszt Elek", "NAME")],
            "[REDACTED_NAME] ([REDACTED_DOB], férfi)",
        ),
        # The model found only one half of the name.
        ("nagymama (Teszt Anna)", [("Anna", "NAME")], "nagymama ([REDACTED_NAME])"),
        ("Teszt-Minta Elek", [("Minta Elek", "NAME")], "[REDACTED_NAME]"),
        # The model took a test, a drug or a row of results for a person or a place.
        ("Hamilton 19 pont", [("Hamilton", "NAME")], "Hamilton 19 pont"),
        ("Mintacor 5 mg", [("Mintacor", "LOCATION")], "Mintacor 5 mg"),
        (
            "| Mintasejt | 4,5 | G/l | 4,0 - 10,0 |",
            [("Mintasejt", "ORGANIZATION")],
            "| Mintasejt | 4,5 | G/l | 4,0 - 10,0 |",
        ),
    ],
)
def test_finds_of_the_model_are_completed_or_dropped(text, found, expected):
    from redactor import PiiSpan, _find_all_pii, _redact

    model = [
        PiiSpan(text.index(word), text.index(word) + len(word), label, word, score=0.95)
        for word, label in found
    ]
    assert _redact(text, _find_all_pii(text, model).spans) == expected


# --- Numbered people ---


def _numbered(marked: str) -> list[int | None]:
    """The number of each name. «...» marks what the finder found."""
    from redactor import PiiSpan, _number_people

    text, spans = "", []
    for i, piece in enumerate(re.split("[«»]", marked)):
        if i % 2:
            spans.append(PiiSpan(len(text), len(text) + len(piece), "NAME", piece))
        text += piece
    numbers = _number_people(text, spans)
    return [numbers.get(s.start) for s in spans]


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        # one person in many forms
        ("Név: «Teszt Elek» «TESZT ELEK» «Elek Teszt» «Teszt Eleknek» «Teszt Elekkel»", [1] * 5),
        ("«Kiss Béla» «KISS BELA» «Béla»", [1, 1, 1]),
        ("Dr. «Kovács Pál», Dr. «Kováccsal», «Kovács Pál dr.»", [1, 1, 1]),
        ("Dr. «Minta Éva», Dr. «Minta É.»", [1, 1]),
        ("«Teszt-Minta Elek», «Teszt-\nMinta Elek», «Minta Elek»", [1, 1, 1]),
        ("«Kovács Pálné», «Kovácsné»", [1, 1]),
        # the numbers go in reading order, and an inflected form can come first
        ("«Minta Évának», «Teszt Elek», «Minta Éva»", [1, 2, 1]),
        # two people
        ("«Teszt Elek» «Teszt Pál»", [1, 2]),
        ("«Teszt Pál» «Teszt Pálné»", [1, 2]),
        ("«Teszt Renát» «Teszt Renáta»", [1, 2]),
        ("Név: «Teszt Elek» Dr. «Teszt»", [1, 2]),
        ("«Teszt Elek»\nDr. «Minta Pál»\n«Teszt»", [1, 2, 1]),
        ("Név: «Teszt Anna» Anyja neve: «Teszt Anna» «Teszt Anna»", [1, 2, 1]),
        ("Név: «Teszt Elek» Anyja neve: «Minta Anna» «Minta Anna»", [1, 2, 2]),
        ("id. «Teszt Elek», ifj. «Teszt Elek», «ifj. Teszt Elek»", [1, 2, 2]),
        ("ifj. «Teszt Elek», «Teszt Elek»", [1, None]),
        # relatives, doctors, father and son, labels in tables and below the name
        ("Beteg neve: «Kovács Pál»\nKezelőorvos: Dr. «Kovács P.»\nLeletező: Dr. «Kovács Péter»", [1, 2, 2]),
        ("«Tóth Á.», «Tóth Ádám», «Tóth Árpád»", [None, 1, 2]),
        ("Beteg neve: «Kovács Pál»\nVizsgálatot végezte: «Kovács P.»", [1, 2]),
        ("Beteg neve: «Kovács Anna Mária»\nAnyja neve: «Kovács Anna»", [1, 2]),
        ("Beteg neve: «Kovács Anna»\nAnyja neve: «Kovács Anna Mária»", [1, 2]),
        ("Beteg neve: «Tóth Mária»\nAnyja neve: «Tóth M. Anna»", [1, 2]),
        ("Beteg: «Kovács Anna»\nAnyja neve: «Kovács Anna»", [1, 2]),
        ("«Kovács Anna» (szül.: 1980.01.02, anyja neve: «Kovács Anna»)", [None, 1]),
        ("Név: «Kovács Anna», an.: «Kovács Anna»", [1, 2]),
        ("| Név | Anyja neve |\n|---|---|\n| «Kovács Anna» | «Kovács Anna» |", [1, 2]),
        ("«Kovács Anna»\nBeteg neve\n«Kovács Anna»\nAnyja neve\n", [1, 2]),
        ("Név: «Nagy-Kovács Eszter»\nSzületési név: «Kovács Eszter»\nAnyja neve: «Nagy Eszter»", [1, 1, 2]),
        ("Beteg neve: «Kovács Éva»\n«Kovács» doktor úr látta. «Kovács» főorvos úr kérte.", [1, 2, 2]),
        ("Beteg neve: «Kovács Pál»\napja, id. «Kovács Pál»", [1, 2]),
        ("ifj. Dr. «Teszt Pál», id. Dr. «Teszt Pál»", [1, 2]),
        ("«Teszt Pál» ifj., «Teszt Pál» id.", [1, 2]),
        ("ifjabb «Teszt Pál», idősebb «Teszt Pál», «Teszt Pál»", [1, 2, None]),
        ("Név: ifj. «Teszt Pál»\n«Teszt Pál» jól van", [1, 1]),
        ("«Kovács Mária» «Kovács Marián»", [1, 2]),
        ("«Kovács Júlia» Dr. «Kovács Julián»", [1, 2]),
        ("«Teszt Marti» «Teszt Martin»", [1, 2]),
        ("Név: «Péter Gábor»\nDr. «Gábor Péter»", [1, None]),
        ("Név: «Kovács Pál»\nDr. «Kovács Pál»", [1, None]),
        ("Név: «Kovács Anna»\nAnyja szerint «Kovács Anna» lázas", [1, 1]),
        ("«Kovács Pálné» «Kovácsnénak»", [1, 1]),
        ("Név: «Kovács Pálné Nagy Éva»\nSzületési név: «Nagy Éva»", [1, 1]),
        ("Név: «Teszt Elek» Anyja neve: «Minta Anna» «Minta Anna» «Anna»", [1, 2, 2, 2]),
        ("Név: «Teszt Elek»\nHozzátartozó neve: «Teszt Elek»", [1, 2]),
        ("Név\n«Teszt Anna»\nAnyja neve\n«Teszt Anna»\n", [1, 2]),
        ("Név:\n«Teszt Anna»\nAnyja neve:\n«Minta Eszter»\n", [1, 2]),
        ("Név: «Teszt Elek». Felesége, «Teszt Anna» kíséri. «Teszt Anna» szerint", [1, 2, 2]),
        ("Anyja neve: «Minta Anna», kapcsolattartó: «Minta Anna»", [1, 1]),
        ("Beteg neve: «Teszt Elek»\nBeküldő orvos: «Minta Pál»\n«Minta Pál»", [1, 2, 2]),
        # words of a relative, staff, long labels, a sentence that ends in such a word
        ("| Beteg neve | Kezelőorvos |\n|---|---|\n| «Kovács Pál» | «Kovács P.» |", [1, 2]),
        ("Beteg neve: «Kovács Pál»\nAsszisztens: «Kovács P.»", [1, 2]),
        ("Beteg neve: «Kovács Pál»\n«Kovács» nővér adta be", [1, 2]),
        ("Név: «Kovács Anna Mária»\nHúga, «Kovács Anna» epilepsziás", [1, 2]),
        ("Név: «Kovács Pál»\nNagyapja, «Kovács Pál»", [1, 2]),
        ("Név: «Teszt Elek»\nApja: id. «Kovács Pál»\nFia: ifj. «Kovács Pál»", [1, 2, 3]),
        ("Név: «Teszt Elek»\nAnyja: «Tóth Anna»\nLánya: «Tóth Anna»", [1, 2, 3]),
        ("Név: «Kovács Anna»\nHozzátartozó neve, telefonszáma: «Kovács Anna»", [1, 2]),
        ("Név: «Kovács Anna»\nAnyja neve, születési helye: «Kovács Anna»", [1, 2]),
        ("Név: «Kovács Pál» Orvos: Dr. «Kovács»", [1, 2]),
        ("Név: «Fazekas Ilona»\nKísérte az anyja. «Fazekas Ilona» nem dohányzik", [1, 1]),
        ("Név: «Kovács Pál»\nKísérte a felesége.\n«Kovács Pál» jól van", [1, 1]),
        ("Név: «Kovács Pál»\nKísérte a felesége\n«Kovács Pál» jól van", [1, 1]),
        ("Név: «Kovács Pálné Nagy Éva»\nSzületési név: «Nagy Éva»\n«Kovács Pálné» jól van", [1, 1, 1]),
        ("Név: «Teszt Elek»\nAnyja neve.......: «Minta Anna»\nKapcsolattartó: «Minta Anna»", [1, 2, 2]),
        ("Név, születési idő: «Teszt Elek», 1980\n«Teszt Elek»", [1, 1]),
        ("Beteg neve: Dr. «Teszt Elek»\n«Teszt Elek» jól van. Kezelőorvos: Dr. «Teszt Pál»", [1, 1, 2]),
        ("Beutalt neve: «ifj. Teszt Elek»\nSzületési név: «Teszt Elek»", [1, 1]),
        # not sure who it is
        ("«Teszt Elek» «Teszt Pál» «Teszt»", [1, 2, None]),
        ("Dr. «Teszt Pál» «Teszt»", [1, None]),
        ("id. «Teszt Elek», ifj. «Teszt Elek», «Teszt Elek»", [1, 2, None]),
        ("Name: «Teszt», Virág. Kíséri: «Teszt Elek»", [None, 1]),
        ("«Teszt Elek Minta Éva» «Teszt Elek» «Minta Éva»", [None, 1, 2]),
        ("«123»", [None]),
    ],
)
def test_people_get_numbers(text, numbers):
    assert _numbered(text) == numbers


def test_the_numbers_are_in_the_text_and_not_in_the_file_name(monkeypatch):
    import redactor

    text = "Név: Teszt Elek\nTAJ: 123 456 788\nDr. Minta Pál\nTeszt Elek jól van."
    monkeypatch.setattr(redactor, "convert_pdf_detailed", lambda path, converter: (text, []))
    monkeypatch.setattr(redactor, "_find_ner_pii", lambda text, nlp: [])
    redacted, counts, _ = redactor.process_file_detailed("x.pdf", None, None)
    assert redacted == (
        "Név: [REDACTED_NAME_1]\nTAJ: [REDACTED_TAJ]\nDr. [REDACTED_NAME_2]\n[REDACTED_NAME_1] jól van."
    )
    assert counts == {"NAME": 3, "TAJ": 1}
    assert redactor.redact_filename("Teszt Elek.pdf") == "[REDACTED_NAME]"


def test_manual_redaction_leaves_numbered_placeholders_whole(tmp_path):
    from redactor import manual_redact_folder

    file = tmp_path / "lelet.md"
    file.write_text("[REDACTED_NAME_1] és Name", encoding="utf-8")
    assert manual_redact_folder(str(tmp_path), "Name", "CUSTOM") == (1, 1)
    assert file.read_text(encoding="utf-8") == "[REDACTED_NAME_1] és [REDACTED_CUSTOM]"


def test_many_people_are_numbered_quickly():
    text = "\n".join(f"«Teszt{a}{b} Elek{b}{a}»" for a in "abcdefghijklmnop" for b in "abcdefghij")
    start = time.perf_counter()
    assert len(set(_numbered(text))) == 160
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Orvosok: Dr. Teszt Éva Dr. Minta Géza", "Orvosok: [REDACTED_NAME] Dr. [REDACTED_NAME]"),
        ("Dr. Teszt Pál\nTeszt Pál panaszmentes", "Dr. [REDACTED_NAME]\n[REDACTED_NAME] panaszmentes"),
        ("Beteg neve: Teszt-\nMinta Elek", "Beteg neve: [REDACTED_NAME]"),
    ],
)
def test_two_names_together_are_two_finds(text, expected):
    from redactor import _find_all_pii, _redact

    assert _redact(text, _find_all_pii(text).spans) == expected

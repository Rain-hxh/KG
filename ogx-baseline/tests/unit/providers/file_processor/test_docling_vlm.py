# Copyright (c) The OGX Contributors.
# All rights reserved.
#
# This source code is licensed under the terms described in the LICENSE file in
# the root directory of this source tree.

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from docling.models.inference_engines.vlm.base import VlmEngineInput
from PIL import Image

from ogx.providers.inline.file_processor.docling.config import DoclingFileProcessorConfig
from ogx.providers.inline.file_processor.docling.vlm_engine import OgxInferenceVlmEngine


def _make_chat_response(text: str, finish_reason: str = "stop"):
    """Build a minimal chat completion response object."""
    message = SimpleNamespace(content=text)
    choice = SimpleNamespace(message=message, finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice])


def _make_inference_api(response_text: str = "extracted text", finish_reason: str = "stop"):
    """Build a mock inference API that returns a canned response."""
    api = MagicMock()
    api.openai_chat_completion = AsyncMock(
        return_value=_make_chat_response(response_text, finish_reason),
    )
    return api


def _make_vlm_input(prompt: str = "Describe this image.") -> VlmEngineInput:
    """Build a VlmEngineInput with a small test image."""
    image = Image.new("RGB", (10, 10), color="red")
    return VlmEngineInput(
        image=image,
        prompt=prompt,
        temperature=0.0,
        max_new_tokens=256,
        stop_strings=[],
    )


class TestOgxInferenceVlmEngine:
    def setup_method(self):
        self.loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._loop_thread.start()
        self.inference_api = _make_inference_api()
        self.engine = OgxInferenceVlmEngine(
            inference_api=self.inference_api,
            model="granite-docling-258M",
            event_loop=self.loop,
        )

    def teardown_method(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._loop_thread.join(timeout=5)
        self.loop.close()

    def test_predict_batch_empty(self):
        assert self.engine.predict_batch([]) == []

    def test_predict_single_returns_text(self):
        inference_api = _make_inference_api("hello world")
        engine = OgxInferenceVlmEngine(
            inference_api=inference_api,
            model="granite-docling-258M",
            event_loop=self.loop,
        )

        results = engine.predict_batch([_make_vlm_input()])

        assert len(results) == 1
        assert results[0].text == "hello world"
        assert results[0].stop_reason == "end_of_sequence"

    def test_predict_single_passes_correct_model(self):
        self.engine.predict_batch([_make_vlm_input()])

        call_args = self.inference_api.openai_chat_completion.call_args
        request = call_args[0][0]
        assert request.model == "granite-docling-258M"

    def test_predict_single_sends_image_and_prompt(self):
        self.engine.predict_batch([_make_vlm_input("Extract tables.")])

        call_args = self.inference_api.openai_chat_completion.call_args
        request = call_args[0][0]
        messages = request.messages
        assert len(messages) == 1

        content = messages[0].content
        assert len(content) == 2
        assert content[0].image_url.url.startswith("data:image/png;base64,")
        assert content[1].text == "Extract tables."

    def test_predict_single_sets_temperature_and_max_tokens(self):
        inp = VlmEngineInput(
            image=Image.new("RGB", (10, 10)),
            prompt="test",
            temperature=0.5,
            max_new_tokens=128,
            stop_strings=["<end>"],
        )
        self.engine.predict_batch([inp])

        request = self.inference_api.openai_chat_completion.call_args[0][0]
        assert request.temperature == 0.5
        assert request.max_tokens == 128
        assert request.stop == ["<end>"]
        assert request.stream is False

    def test_predict_single_length_stop_reason(self):
        inference_api = _make_inference_api("truncated", finish_reason="length")
        engine = OgxInferenceVlmEngine(
            inference_api=inference_api,
            model="test-model",
            event_loop=self.loop,
        )

        results = engine.predict_batch([_make_vlm_input()])
        assert results[0].stop_reason == "length"

    def test_predict_single_content_filter_stop_reason(self):
        inference_api = _make_inference_api("", finish_reason="content_filter")
        engine = OgxInferenceVlmEngine(
            inference_api=inference_api,
            model="test-model",
            event_loop=self.loop,
        )

        results = engine.predict_batch([_make_vlm_input()])
        assert results[0].stop_reason == "content_filtered"

    def test_predict_single_includes_metadata(self):
        results = self.engine.predict_batch([_make_vlm_input()])
        assert results[0].metadata["model"] == "granite-docling-258M"
        assert "generation_time" in results[0].metadata

    def test_predict_batch_multiple_inputs(self):
        inputs = [_make_vlm_input(f"prompt {i}") for i in range(3)]
        results = self.engine.predict_batch(inputs)

        assert len(results) == 3
        assert self.inference_api.openai_chat_completion.call_count == 3

    def test_predict_single_inference_error_returns_error_output(self):
        inference_api = _make_inference_api()
        inference_api.openai_chat_completion = AsyncMock(
            side_effect=RuntimeError("connection refused"),
        )
        engine = OgxInferenceVlmEngine(
            inference_api=inference_api,
            model="test-model",
            event_loop=self.loop,
        )

        results = engine.predict_batch([_make_vlm_input()])
        assert len(results) == 1
        assert results[0].text == ""
        assert results[0].stop_reason == "error"


class TestDoclingFileProcessorVlmConfig:
    def _capture_standard_pdf_pipeline_options(
        self,
        monkeypatch: pytest.MonkeyPatch,
        artifacts_path: str | None,
    ):
        """Instantiate the standard pipeline and capture the PDF pipeline options."""
        try:
            from ogx.providers.inline.file_processor.docling import docling as docling_module
        except ImportError:
            pytest.skip("docling not fully installed")

        captured: dict[str, object] = {}

        class CapturingPdfFormatOption:
            """Capture pipeline options without constructing Docling's real format option."""

            def __init__(self, *, pipeline_options, **kwargs):
                captured["pipeline_options"] = pipeline_options
                captured["format_option_kwargs"] = kwargs

        class CapturingDocumentConverter:
            """Avoid real Docling converter initialization during configuration tests."""

            def __init__(self, *, format_options):
                captured["format_options"] = format_options

        if artifacts_path is None:
            monkeypatch.delenv("DOCLING_ARTIFACTS_PATH", raising=False)
        else:
            monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", artifacts_path)
        monkeypatch.setattr(docling_module, "PdfFormatOption", CapturingPdfFormatOption)
        monkeypatch.setattr(docling_module, "DocumentConverter", CapturingDocumentConverter)

        config = DoclingFileProcessorConfig(do_ocr=True, vlm_model=None)
        processor = docling_module.DoclingFileProcessor(config, files_api=MagicMock(), inference_api=MagicMock())

        assert processor._vlm_enabled is False
        assert captured["format_option_kwargs"] == {}
        return captured["pipeline_options"]

    def test_standard_pipeline_keeps_default_artifacts_path_when_env_unset(self, monkeypatch):
        """Unset DOCLING_ARTIFACTS_PATH should preserve Docling's default artifact resolution."""
        pipeline_options = self._capture_standard_pdf_pipeline_options(monkeypatch, artifacts_path=None)

        assert pipeline_options.do_ocr is True
        assert getattr(pipeline_options, "artifacts_path", None) is None

    def test_standard_pipeline_uses_docling_artifacts_path_from_environment(self, monkeypatch):
        """Set DOCLING_ARTIFACTS_PATH should route standard PDF processing to local model artifacts."""
        pipeline_options = self._capture_standard_pdf_pipeline_options(
            monkeypatch,
            artifacts_path="/tmp/docling-models-test",
        )

        assert pipeline_options.do_ocr is True
        assert pipeline_options.artifacts_path == Path("/tmp/docling-models-test")

    def test_chunking_uses_local_nomic_tokenizer(self, monkeypatch):
        """Auto chunking should use the local Nomic tokenizer instead of Docling's default MiniLM tokenizer."""
        try:
            from ogx.providers.inline.file_processor.docling import docling as docling_module
        except ImportError:
            pytest.skip("docling not fully installed")

        captured: dict[str, object] = {}
        tokenizer = object()

        def capture_from_pretrained(**kwargs):
            captured["from_pretrained_kwargs"] = kwargs
            return tokenizer

        class CapturingHybridChunker:
            """Capture tokenizer wiring without loading Docling's default tokenizer."""

            def __init__(self, *, tokenizer):
                captured["hybrid_tokenizer"] = tokenizer

            def chunk(self, doc):
                return []

        monkeypatch.setattr(docling_module.HuggingFaceTokenizer, "from_pretrained", capture_from_pretrained)
        monkeypatch.setattr(docling_module, "HybridChunker", CapturingHybridChunker)

        processor = object.__new__(docling_module.DoclingFileProcessor)
        processor.config = DoclingFileProcessorConfig(default_chunk_size_tokens=800)

        processor._create_chunks(
            doc=object(),
            document_id="document-id",
            chunking_strategy=SimpleNamespace(type="auto"),
            document_metadata={},
        )

        assert captured["from_pretrained_kwargs"] == {
            "model_name": "nomic-ai/nomic-embed-text-v1.5",
            "max_tokens": 800,
            "local_files_only": True,
        }
        assert captured["hybrid_tokenizer"] is tokenizer

    def test_vlm_model_not_set_uses_standard_pipeline(self):
        config = DoclingFileProcessorConfig()
        assert config.vlm_model is None
        assert config.vlm_preset == "granite_docling"
        assert config.auto_detect_pdf_ocr is False

    def test_sample_run_config_includes_pdf_ocr_detection_defaults(self):
        sample = DoclingFileProcessorConfig.sample_run_config()

        assert sample["auto_detect_pdf_ocr"] is False
        assert sample["pdf_text_detection_sample_pages"] == 5
        assert sample["pdf_text_min_chars_per_page"] == 80
        assert sample["pdf_text_min_page_ratio"] == 1.0

    def test_missing_inference_api_falls_back(self):
        """When vlm_model is set but no inference API, should fall back to standard pipeline."""
        try:
            from ogx.providers.inline.file_processor.docling.docling import DoclingFileProcessor
        except ImportError:
            pytest.skip("docling not fully installed")

        config = DoclingFileProcessorConfig(vlm_model="some-model")
        processor = DoclingFileProcessor(config, files_api=MagicMock(), inference_api=None)
        assert processor._vlm_enabled is False

    def test_invalid_preset_raises_error(self):
        """An invalid vlm_preset should raise ValueError at construction."""
        try:
            from ogx.providers.inline.file_processor.docling.docling import DoclingFileProcessor
        except ImportError:
            pytest.skip("docling not fully installed")

        config = DoclingFileProcessorConfig(vlm_model="some-model", vlm_preset="nonexistent_preset")
        with pytest.raises(ValueError, match="Invalid vlm_preset"):
            DoclingFileProcessor(config, files_api=MagicMock(), inference_api=MagicMock())


class _FakeDoclingDocument:
    def num_pages(self):
        return 1

    def export_to_markdown(self):
        return "converted text"


class _FakeDocumentConverter:
    def __init__(self, name: str):
        self.name = name
        self.converted_paths: list[str] = []

    def convert(self, path: str):
        self.converted_paths.append(path)
        return SimpleNamespace(document=_FakeDoclingDocument())


class _FakePdfPage:
    def __init__(self, text: str | None):
        self.text = text

    def extract_text(self):
        return self.text


class _FakePdfReader:
    def __init__(self, texts: list[str | None], encrypted: bool = False):
        self.is_encrypted = encrypted
        self.pages = [_FakePdfPage(text) for text in texts]


class TestDoclingFileProcessorPdfOcrRouting:
    def _make_processor(
        self,
        config: DoclingFileProcessorConfig,
        base_converter: _FakeDocumentConverter | None = None,
        *,
        vlm_enabled: bool = False,
    ):
        try:
            from ogx.providers.inline.file_processor.docling import docling as docling_module
        except ImportError:
            pytest.skip("docling not fully installed")

        processor = object.__new__(docling_module.DoclingFileProcessor)
        processor.config = config
        processor.files_api = MagicMock()
        processor.inference_api = MagicMock()
        processor._vlm_enabled = vlm_enabled
        processor.converter = base_converter or _FakeDocumentConverter("base")
        processor._no_ocr_converter = None
        processor._converter_lock = threading.Lock()
        return processor

    def _patch_pdf_reader(self, monkeypatch: pytest.MonkeyPatch, texts: list[str | None]):
        import pypdf

        monkeypatch.setattr(pypdf, "PdfReader", lambda _path: _FakePdfReader(texts))

    def test_sample_indices_cover_first_middle_and_last_pages(self):
        processor = self._make_processor(DoclingFileProcessorConfig())

        assert processor._sample_pdf_page_indices(100, 5) == [0, 25, 50, 74, 99]

    def test_auto_detect_disabled_uses_configured_do_ocr(self, monkeypatch):
        import pypdf

        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=False, do_ocr=True),
            base_converter,
        )
        monkeypatch.setattr(pypdf, "PdfReader", MagicMock(side_effect=AssertionError("should not detect PDF text")))

        response = processor._process_content(b"%PDF-fake", "report.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "configured"

    def test_explicit_do_ocr_false_does_not_reopen_ocr(self, monkeypatch):
        import pypdf

        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=False),
            base_converter,
        )
        monkeypatch.setattr(pypdf, "PdfReader", MagicMock(side_effect=AssertionError("should not detect PDF text")))

        response = processor._process_content(b"%PDF-fake", "report.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is False
        assert response.metadata["ocr_route"] == "configured"

    def test_text_pdf_routes_to_no_ocr_converter(self, monkeypatch):
        self._patch_pdf_reader(monkeypatch, ["A" * 100, "B" * 100, "C" * 100])
        base_converter = _FakeDocumentConverter("base")
        no_ocr_converter = _FakeDocumentConverter("no-ocr")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True),
            base_converter,
        )
        processor._build_converter = MagicMock(return_value=no_ocr_converter)

        response = processor._process_content(b"%PDF-fake", "report.pdf", None, None, 0)

        assert not base_converter.converted_paths
        assert no_ocr_converter.converted_paths
        processor._build_converter.assert_called_once_with(do_ocr=False)
        assert response.metadata["do_ocr"] is False
        assert response.metadata["ocr_route"] == "text_pdf"

    def test_scanned_pdf_uses_ocr_converter(self, monkeypatch):
        self._patch_pdf_reader(monkeypatch, ["", None, "   "])
        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True),
            base_converter,
        )
        processor._build_converter = MagicMock(side_effect=AssertionError("should not build alternate converter"))

        response = processor._process_content(b"%PDF-fake", "scan.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "scanned_or_mixed"

    def test_mixed_sampled_pages_use_ocr_converter(self, monkeypatch):
        self._patch_pdf_reader(monkeypatch, ["A" * 100, "", "C" * 100])
        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True),
            base_converter,
        )

        response = processor._process_content(b"%PDF-fake", "mixed.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "scanned_or_mixed"

    def test_detector_exception_falls_back_to_ocr(self, monkeypatch):
        import pypdf

        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True),
            base_converter,
        )
        monkeypatch.setattr(pypdf, "PdfReader", MagicMock(side_effect=RuntimeError("broken pdf")))

        response = processor._process_content(b"%PDF-fake", "broken.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "fallback_ocr"

    def test_non_pdf_does_not_run_detection(self, monkeypatch):
        import pypdf

        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True),
            base_converter,
        )
        monkeypatch.setattr(pypdf, "PdfReader", MagicMock(side_effect=AssertionError("should not detect PDF text")))

        response = processor._process_content(b"plain text", "notes.txt", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "configured"

    def test_vlm_pipeline_does_not_run_auto_ocr_detection(self, monkeypatch):
        import pypdf

        base_converter = _FakeDocumentConverter("base")
        processor = self._make_processor(
            DoclingFileProcessorConfig(auto_detect_pdf_ocr=True, do_ocr=True, vlm_model="vlm-model"),
            base_converter,
            vlm_enabled=True,
        )
        monkeypatch.setattr(pypdf, "PdfReader", MagicMock(side_effect=AssertionError("should not detect PDF text")))

        response = processor._process_content(b"%PDF-fake", "report.pdf", None, None, 0)

        assert base_converter.converted_paths
        assert response.metadata["do_ocr"] is True
        assert response.metadata["ocr_route"] == "vlm"

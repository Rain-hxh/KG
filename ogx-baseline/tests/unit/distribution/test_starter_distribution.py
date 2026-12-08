# Copyright (c) The OGX Contributors.
# All rights reserved.
#
# This source code is licensed under the terms described in the LICENSE file in
# the root directory of this source tree.

"""Tests for the starter distribution provider defaults."""

from ogx.distributions.starter.starter import get_distribution_template


class TestStarterDistribution:
    """Test suite for starter distribution generated provider configuration."""

    def test_file_processor_defaults_to_local_docling(self):
        """Starter should generate local Docling file processor defaults."""
        template = get_distribution_template()

        build_provider_types = [
            provider.provider_type
            for provider in template.providers["file_processors"]
        ]
        assert build_provider_types == ["inline::docling"]

        for settings in template.run_configs.values():
            run_config = settings.run_config(
                template.name,
                template.providers,
            )
            runtime_processors = run_config["providers"]["file_processors"]

            assert len(runtime_processors) == 1

            processor = runtime_processors[0]

            assert processor["provider_id"] == "docling"
            assert processor["provider_type"] == "inline::docling"

            config = processor["config"]

            assert config["default_chunk_size_tokens"] == 800
            assert config["default_chunk_overlap_tokens"] == 400
            assert config["do_ocr"] is True
            assert config["vlm_model"] is None

            assert "inline::auto" not in {
                p["provider_type"]
                for p in runtime_processors
            }
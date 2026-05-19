from __future__ import annotations

import pytest

from dpe.config import DPEConfigError, validate_config


def valid_config() -> dict:
    return {
        "cloud_provider": "aws",
        "data_platforms": {
            "kafka": True,
            "rdbms": True,
            "elasticsearch": False,
            "object_storage": True,
            "spark": False,
        },
        "configuration_management": "ansible",
        "aws": {"region": "us-east-1", "vpc_id": "vpc-123"},
    }


def test_validate_config_accepts_valid_config() -> None:
    config = valid_config()

    assert validate_config(config) is config


def test_validate_config_rejects_unsupported_cloud_provider() -> None:
    config = valid_config()
    config["cloud_provider"] = "digitalocean"

    with pytest.raises(DPEConfigError) as exc_info:
        validate_config(config)

    assert exc_info.value.errors == [
        {
            "field": "cloud_provider",
            "message": "Must be one of: aws, gcp, azure.",
        }
    ]

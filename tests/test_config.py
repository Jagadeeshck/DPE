import pytest

from dpe.config import DPEConfigError, validate_config


def test_validate_config_accepts_valid_config():
    cfg = {
        "cloud_provider": "aws",
        "data_platforms": {"kafka": True},
        "configuration_management": "ansible",
    }
    assert validate_config(cfg) == cfg


def test_validate_config_rejects_provider():
    cfg = {
        "cloud_provider": "digitalocean",
        "data_platforms": {},
        "configuration_management": "ansible",
    }
    with pytest.raises(DPEConfigError):
        validate_config(cfg)

from __future__ import annotations

import pytest

from dpe.tfvars import build_tfvars


def base_config(provider: str) -> dict:
    return {
        "cloud_provider": provider,
        "data_platforms": {
            "kafka": True,
            "rdbms": False,
            "elasticsearch": True,
            "object_storage": False,
            "spark": True,
        },
        "configuration_management": "scripts",
        "observability": {"backend": "opensearch"},
    }


def test_aws_config_maps_to_tfvars(monkeypatch: pytest.MonkeyPatch) -> None:
    config = base_config("aws")
    monkeypatch.setenv("DPE_RDBMS_PASSWORD", "localdevsecret")
    config["aws"] = {
        "region": "us-west-2",
        "vpc_id": "vpc-123",
        "kafka_cluster_name": "analytics-kafka",
        "kafka_subnets": ["subnet-a"],
        "kafka_kms_key_arn": "arn:aws:kms:test",
        "rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"},
    }

    tfvars = build_tfvars(config, "aws")

    assert tfvars["rdbms_password"] == "localdevsecret"
    assert tfvars["enable_kafka"] is True
    assert tfvars["enable_rdbms"] is False
    assert tfvars["enable_elasticsearch"] is True
    assert tfvars["enable_object_storage"] is False
    assert tfvars["enable_spark"] is True
    assert tfvars["observability_backend"] == "opensearch"
    assert tfvars["aws_region"] == "us-west-2"
    assert tfvars["vpc_id"] == "vpc-123"
    assert tfvars["kafka_cluster_name"] == "analytics-kafka"
    assert tfvars["kafka_subnets"] == ["subnet-a"]
    assert tfvars["kafka_kms_key_arn"] == "arn:aws:kms:test"


def test_gcp_config_maps_to_tfvars() -> None:
    config = base_config("gcp")
    config["gcp"] = {
        "project": "dpe-test",
        "region": "us-central1",
        "zone": "us-central1-a",
        "network": "default",
        "streaming_topic_name": "events",
        "rdbms_password": {"secret_ref": "gcp-secretmanager://projects/my-gcp-project/secrets/dpe-rdbms-password/versions/latest"},
    }

    with pytest.raises(ValueError, match="Secret reference resolution is not implemented yet"):
        build_tfvars(config, "gcp")


def test_azure_config_maps_to_tfvars(monkeypatch: pytest.MonkeyPatch) -> None:
    config = base_config("azure")
    monkeypatch.setenv("DPE_RDBMS_PASSWORD", "azuresecret")
    config["azure"] = {
        "location": "westeurope",
        "resource_group_name": "dpe-rg",
        "eventhub_namespace_name": "dpe-ns",
        "eventhub_name": "events",
        "storage_account_name": "dpeplatformsa",
        "rdbms_admin_password": {"value_from_env": "DPE_RDBMS_PASSWORD"},
    }

    tfvars = build_tfvars(config, "azure")

    assert tfvars["rdbms_admin_password"] == "azuresecret"
    assert tfvars["enable_streaming"] is True


def test_tfvars_missing_env_var_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    config = base_config("aws")
    monkeypatch.delenv("DPE_RDBMS_PASSWORD", raising=False)
    config["aws"] = {
        "region": "us-west-2",
        "vpc_id": "vpc-123",
        "rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"},
    }

    with pytest.raises(ValueError, match="but it is not set"):
        build_tfvars(config, "aws")

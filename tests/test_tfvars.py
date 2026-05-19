from __future__ import annotations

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


def test_aws_config_maps_to_tfvars() -> None:
    config = base_config("aws")
    config["aws"] = {
        "region": "us-west-2",
        "vpc_id": "vpc-123",
        "kafka_cluster_name": "analytics-kafka",
        "kafka_subnets": ["subnet-a"],
        "kafka_kms_key_arn": "arn:aws:kms:test",
    }

    tfvars = build_tfvars(config, "aws")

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
    }

    tfvars = build_tfvars(config, "gcp")

    assert tfvars["enable_streaming"] is True
    assert tfvars["enable_rdbms"] is False
    assert tfvars["enable_elasticsearch"] is True
    assert tfvars["enable_object_storage"] is False
    assert tfvars["enable_spark"] is True
    assert tfvars["observability_backend"] == "opensearch"
    assert tfvars["project"] == "dpe-test"
    assert tfvars["region"] == "us-central1"
    assert tfvars["zone"] == "us-central1-a"
    assert tfvars["network"] == "default"
    assert tfvars["streaming_topic_name"] == "events"


def test_azure_config_maps_to_tfvars() -> None:
    config = base_config("azure")
    config["azure"] = {
        "location": "westeurope",
        "resource_group_name": "dpe-rg",
        "eventhub_namespace_name": "dpe-ns",
        "eventhub_name": "events",
        "storage_account_name": "dpeplatformsa",
    }

    tfvars = build_tfvars(config, "azure")

    assert tfvars["enable_streaming"] is True
    assert tfvars["enable_rdbms"] is False
    assert tfvars["enable_elasticsearch"] is True
    assert tfvars["enable_object_storage"] is False
    assert tfvars["enable_spark"] is True
    assert tfvars["observability_backend"] == "opensearch"
    assert tfvars["location"] == "westeurope"
    assert tfvars["resource_group_name"] == "dpe-rg"
    assert tfvars["eventhub_namespace_name"] == "dpe-ns"
    assert tfvars["eventhub_name"] == "events"
    assert tfvars["storage_account_name"] == "dpeplatformsa"

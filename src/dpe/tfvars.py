"""Pure helpers for translating DPE config into Terraform variables."""

from __future__ import annotations

from typing import Any

from dpe.secrets import resolve_secret_value


def build_tfvars(config: dict[str, Any], provider: str) -> dict[str, Any]:
    """Translate high-level config keys into Terraform variables."""

    if provider == "aws":
        return build_aws_tfvars(config)
    if provider == "gcp":
        return build_gcp_tfvars(config)
    if provider == "azure":
        return build_azure_tfvars(config)
    raise ValueError(f"Unsupported provider: {provider}")




def _allow_plaintext(config: dict[str, Any]) -> bool:
    return bool(config.get("allow_plaintext_secrets", False))

def _platforms(config: dict[str, Any]) -> dict[str, Any]:
    platforms = config.get("data_platforms", {})
    return platforms if isinstance(platforms, dict) else {}


def _observability_backend(config: dict[str, Any]) -> str:
    observability = config.get("observability", {})
    if not isinstance(observability, dict):
        return "grafana"
    return observability.get("backend", "grafana")


def build_aws_tfvars(config: dict[str, Any]) -> dict[str, Any]:
    """Build Terraform variables for AWS."""

    platforms = _platforms(config)
    aws = config.get("aws", {})
    tfvars: dict[str, Any] = {
        "enable_kafka": bool(platforms.get("kafka", False)),
        "enable_rdbms": bool(platforms.get("rdbms", False)),
        "enable_elasticsearch": bool(platforms.get("elasticsearch", False)),
        "enable_object_storage": bool(platforms.get("object_storage", False)),
        "enable_spark": bool(platforms.get("spark", False)),
        "observability_backend": _observability_backend(config),
        "aws_region": aws.get("region"),
        "vpc_id": aws.get("vpc_id"),
        "kafka_cluster_name": aws.get("kafka_cluster_name", "dpe-kafka"),
        "kafka_subnets": aws.get("kafka_subnets", []),
        "rdbms_identifier": aws.get("rdbms_identifier", "dpe-db"),
        "rdbms_username": aws.get("rdbms_username", "admin"),
        "rdbms_password": resolve_secret_value(aws.get("rdbms_password"), "aws.rdbms_password", allow_plaintext=_allow_plaintext(config)),
        "rdbms_subnet_group": aws.get("rdbms_subnet_group", ""),
        "rdbms_security_groups": aws.get("rdbms_security_groups", []),
        "elasticsearch_domain_name": aws.get("elasticsearch_domain_name", "dpe-search"),
        "bucket_name": aws.get("bucket_name", "dpe-bucket"),
        "emr_name": aws.get("emr_name", "dpe-emr"),
        "emr_service_role": aws.get("emr_service_role", ""),
        "emr_job_flow_role": aws.get("emr_job_flow_role", ""),
        "emr_subnet_id": aws.get("emr_subnet_id", ""),
    }
    if aws.get("kafka_kms_key_arn"):
        tfvars["kafka_kms_key_arn"] = aws["kafka_kms_key_arn"]
    return tfvars


def build_gcp_tfvars(config: dict[str, Any]) -> dict[str, Any]:
    """Build Terraform variables for GCP."""

    platforms = _platforms(config)
    gcp = config.get("gcp", {})
    return {
        "enable_streaming": bool(platforms.get("kafka", False)),
        "enable_rdbms": bool(platforms.get("rdbms", False)),
        "enable_elasticsearch": bool(platforms.get("elasticsearch", False)),
        "enable_object_storage": bool(platforms.get("object_storage", False)),
        "enable_spark": bool(platforms.get("spark", False)),
        "observability_backend": _observability_backend(config),
        "project": gcp.get("project"),
        "region": gcp.get("region"),
        "zone": gcp.get("zone"),
        "network": gcp.get("network"),
        "streaming_topic_name": gcp.get("streaming_topic_name", "dpe-stream"),
        "rdbms_name": gcp.get("rdbms_name", "dpe-db"),
        "rdbms_username": gcp.get("rdbms_username", "admin"),
        "rdbms_password": resolve_secret_value(gcp.get("rdbms_password"), "gcp.rdbms_password", allow_plaintext=_allow_plaintext(config)),
        "rdbms_database_name": gcp.get("rdbms_database_name", "dpe"),
        "elasticsearch_vm_name": gcp.get("elasticsearch_vm_name", "dpe-search"),
        "bucket_name": gcp.get("bucket_name", "dpe-bucket"),
        "spark_cluster_name": gcp.get("spark_cluster_name", "dpe-spark"),
    }


def build_azure_tfvars(config: dict[str, Any]) -> dict[str, Any]:
    """Build Terraform variables for Azure."""

    platforms = _platforms(config)
    azure = config.get("azure", {})
    return {
        "enable_streaming": bool(platforms.get("kafka", False)),
        "enable_rdbms": bool(platforms.get("rdbms", False)),
        "enable_object_storage": bool(platforms.get("object_storage", False)),
        "enable_elasticsearch": bool(platforms.get("elasticsearch", False)),
        "enable_spark": bool(platforms.get("spark", False)),
        "observability_backend": _observability_backend(config),
        "location": azure.get("location"),
        "resource_group_name": azure.get("resource_group_name", "dpe-rg"),
        "eventhub_namespace_name": azure.get("eventhub_namespace_name", "dpe-namespace"),
        "eventhub_name": azure.get("eventhub_name", "dpe-hub"),
        "rdbms_name": azure.get("rdbms_name", "dpe-db"),
        "rdbms_admin_username": azure.get("rdbms_admin_username", "admin"),
        "rdbms_admin_password": resolve_secret_value(azure.get("rdbms_admin_password"), "azure.rdbms_admin_password", allow_plaintext=_allow_plaintext(config)),
        "storage_account_name": azure.get("storage_account_name", "dpeaccount"),
    }

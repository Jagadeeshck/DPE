from dpe.tfvars import build_tfvars


def base(provider):
    return {"cloud_provider": provider, "data_platforms": {"kafka": True, "rdbms": True, "object_storage": True, "elasticsearch": True, "spark": True}, "configuration_management": "ansible", "observability": {"backend": "grafana"}}


def test_aws_tfvars_mapping():
    cfg = base("aws")
    cfg["aws"] = {"region": "us-east-1", "vpc_id": "vpc-1"}
    out = build_tfvars(cfg, "aws")
    assert out["enable_kafka"] is True
    assert out["aws_region"] == "us-east-1"


def test_gcp_tfvars_mapping():
    cfg = base("gcp")
    cfg["gcp"] = {"project": "proj", "region": "us-central1"}
    out = build_tfvars(cfg, "gcp")
    assert out["enable_streaming"] is True
    assert out["project"] == "proj"


def test_azure_tfvars_mapping():
    cfg = base("azure")
    cfg["azure"] = {"location": "eastus"}
    out = build_tfvars(cfg, "azure")
    assert out["enable_streaming"] is True
    assert out["location"] == "eastus"

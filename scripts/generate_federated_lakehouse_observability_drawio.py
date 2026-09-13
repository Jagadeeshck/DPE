"""Generate the editable federated lakehouse observability reference diagram."""

from pathlib import Path
from xml.etree import ElementTree as ET


OUT = Path(__file__).parents[1] / "docs" / "aws-federated-lakehouse-observability.drawio"


def main() -> None:
    mxfile = ET.Element("mxfile", host="app.diagrams.net", agent="DPE architecture generator", version="24.7.17")
    diagram = ET.SubElement(mxfile, "diagram", id="federated-dlh-observability", name="Reference Architecture")
    model = ET.SubElement(diagram, "mxGraphModel", dx="2600", dy="1800", grid="1", gridSize="10", guides="1", tooltips="1", connect="1", arrows="1", fold="1", page="1", pageScale="1", pageWidth="2700", pageHeight="1900", math="0", shadow="0")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")

    def box(i, value, x, y, w, h, style, parent="1"):
        cell = ET.SubElement(root, "mxCell", id=i, value=value, style=style, vertex="1", parent=parent)
        ET.SubElement(cell, "mxGeometry", x=str(x), y=str(y), width=str(w), height=str(h), **{"as": "geometry"})
        return cell

    def edge(i, source, target, color="#64748B", dashed=False, label="", width=2, waypoints=None, bidi=False):
        style = f"edgeStyle=orthogonalEdgeStyle;rounded=1;orthogonalLoop=1;jettySize=auto;html=1;strokeColor={color};strokeWidth={width};endArrow=block;endFill=1;"
        if dashed:
            style += "dashed=1;dashPattern=8 6;"
        if bidi:
            style += "startArrow=block;startFill=1;"
        cell = ET.SubElement(root, "mxCell", id=i, value=label, style=style, edge="1", parent="1", source=source, target=target)
        geo = ET.SubElement(cell, "mxGeometry", relative="1", **{"as": "geometry"})
        if waypoints:
            arr = ET.SubElement(geo, "Array", **{"as": "points"})
            for px, py in waypoints:
                ET.SubElement(arr, "mxPoint", x=str(px), y=str(py))

    title = "text;html=1;strokeColor=none;fillColor=none;align=left;verticalAlign=middle;fontFamily=Helvetica;"
    boundary = "rounded=1;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingTop=12;spacingLeft=16;fontSize=18;fontStyle=1;strokeWidth=3;fillOpacity=12;"
    group = "rounded=1;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingTop=8;spacingLeft=10;fontSize=14;fontStyle=1;strokeWidth=1.5;fillColor=#FFFFFF;"
    card = "rounded=1;whiteSpace=wrap;html=1;align=center;verticalAlign=middle;fontSize=12;strokeWidth=1.5;fillColor=#FFFFFF;shadow=0;"
    note = "rounded=1;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacing=8;fontSize=11;strokeColor=#94A3B8;fillColor=#F8FAFC;"

    def aws(i, name, icon, x, y, w=125, h=64, parent="1", color="#232F3E"):
        style = f"shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{icon};html=1;verticalLabelPosition=bottom;verticalAlign=top;align=center;spacingTop=-2;fontSize=11;fontColor={color};"
        return box(i, name, x, y, w, h, style, parent)

    box("title", "<b>AWS Federated Data Lakehouse — Observability Framework Reference Architecture</b>", 40, 20, 2520, 42, title + "fontSize=28;fontColor=#172B4D;")
    box("subtitle", "Multi-account AWS architecture | Central GitLab &amp; Terraform | Central DLH Transit Gateway | OpenTelemetry-first application observability | CloudWatch cross-account AWS-native observability", 40, 62, 2520, 28, title + "fontSize=14;fontColor=#475569;")

    # Delivery layer (outside AWS boundaries)
    box("gitlab_layer", "CENTRAL GITLAB / SOFTWARE DELIVERY (outside AWS)", 240, 110, 2080, 250, boundary + "strokeColor=#6B4FBB;fillColor=#F5F3FF;")
    box("repo", "<b>Central GitLab Repository</b><br/><br/>Terraform modules · application code · platform code<br/>OpenTelemetry + observability + monitoring configuration<br/>dashboards-as-code · alerts-as-code · IAM/policy configuration", 275, 160, 390, 150, card + "strokeColor=#FC6D26;fillColor=#FFF7ED;fontSize=13;")
    box("pipeline", "<b>GitLab CI/CD</b><br/><br/>GitLab Runner → Terraform plan<br/>security / policy checks → Terraform apply<br/>deployment pipelines", 710, 160, 300, 150, card + "strokeColor=#FC6D26;fillColor=#FFF7ED;fontSize=13;")
    box("modules", "<b>Reusable Terraform modules</b><br/><br/>network · IAM roles · endpoints · OAM links<br/>OTel collectors · CloudWatch · dashboards<br/>alerting · security configuration", 1055, 160, 340, 150, card + "strokeColor=#2563EB;fillColor=#EFF6FF;")
    box("workspaces", "<b>Terraform workspaces + account variables</b><br/><br/>workspace-central-dlh · workspace-observability<br/>workspace-dlh-dev/test/prod<br/>workspace-dlh-domain-a/b · workspace-dlh-n", 1440, 160, 390, 150, card + "strokeColor=#2563EB;fillColor=#EFF6FF;")
    box("oidc", "<b>AWS IAM OIDC / AssumeRole</b><br/><br/>Short-lived credentials only<br/>least-privilege deployment roles<br/><b>No static AWS access keys</b>", 1875, 160, 390, 150, card + "strokeColor=#2563EB;fillColor=#EFF6FF;")
    edge("d1", "repo", "pipeline", "#2563EB", label="commit / merge", width=3)
    edge("d2", "pipeline", "modules", "#2563EB", label="plan · check · apply", width=3)
    edge("d3", "modules", "workspaces", "#2563EB", width=3)
    edge("d4", "workspaces", "oidc", "#2563EB", label="OIDC authentication", width=3)

    # Organization boundary and on-premises
    box("org", "AWS ORGANIZATION / FEDERATED DATA LAKEHOUSE ESTATE", 240, 390, 2320, 1350, boundary + "strokeColor=#232F3E;fillColor=#F8FAFC;fillOpacity=25;")
    box("onprem", "<b>On-Premises Enterprise Systems</b><br/><br/>data sources · users · operations<br/>enterprise DNS · ITSM", 20, 610, 195, 150, card + "strokeColor=#64748B;fillColor=#F1F5F9;")

    # Central DLH account
    box("central_dlh", "Central DLH Account — Network &amp; Shared Services", 280, 440, 1050, 510, boundary + "strokeColor=#ED7100;fillColor=#FFF7ED;")
    box("net_group", "NETWORKING / INSPECTION VPC", 310, 500, 590, 405, group + "strokeColor=#ED7100;fillColor=#FFFBEB;")
    aws("dx", "AWS Direct Connect", "direct_connect", 330, 555)
    aws("vpn", "Site-to-Site VPN<br/>(fallback)", "site_to_site_vpn", 470, 555)
    aws("dxgw", "Direct Connect<br/>Gateway", "direct_connect_gateway", 610, 555)
    aws("tgw", "AWS Transit Gateway", "transit_gateway", 750, 555, 130, 70)
    box("tgwrt", "<b>TGW route tables</b><br/>segmentation · propagation<br/>VPC attachments", 690, 660, 190, 85, card + "strokeColor=#ED7100;")
    aws("firewall", "AWS Network Firewall<br/>central egress", "network_firewall", 330, 680)
    aws("r53", "Route 53 Resolver", "route_53", 470, 680)
    box("dns", "Inbound + outbound resolver endpoints<br/>Private Hosted Zones · private DNS", 600, 780, 280, 75, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("endpoints", "<b>Private service access</b><br/>Interface + Gateway Endpoints<br/>AWS PrivateLink · endpoint policies<br/>NAT only if required · no default IGW", 330, 780, 240, 105, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("shared_group", "SHARED PLATFORM / SECURITY SERVICES", 925, 500, 375, 405, group + "strokeColor=#ED7100;fillColor=#FFFBEB;")
    aws("state", "S3 Terraform<br/>remote state", "s3", 950, 560, 100, 60)
    aws("lock", "DynamoDB<br/>state locking", "dynamodb", 1070, 560, 100, 60)
    aws("kms", "AWS KMS", "key_management_service", 1190, 560, 85, 60)
    aws("secrets", "Secrets Manager", "secrets_manager", 950, 670, 100, 60)
    aws("ssm", "Systems Manager<br/>+ Parameter Store", "systems_manager", 1070, 670, 105, 60)
    aws("iam", "Shared IAM /<br/>security patterns", "identity_and_access_management", 1190, 670, 85, 60)
    aws("configagg", "AWS Config<br/>aggregation", "config", 950, 780, 100, 60)
    box("controls", "Central inspection controls<br/>KMS encryption · SCP alignment<br/>cross-account IAM patterns", 1070, 780, 205, 95, card + "strokeColor=#ED7100;")

    # Central Observability
    box("obs", "Central Observability Account", 1360, 440, 1160, 650, boundary + "strokeColor=#147EBA;fillColor=#EFF6FF;")
    box("obsvpc", "OBSERVABILITY VPC — PRIVATE SUBNETS", 1390, 500, 585, 340, group + "strokeColor=#147EBA;fillColor=#F0F9FF;")
    box("obsattach", "TGW attachment<br/>private routes + SGs", 1410, 555, 140, 70, card + "strokeColor=#64748B;fillColor=#F8FAFC;")
    box("nlb", "<b>Internal NLB</b><br/>private OTLP endpoint", 1580, 555, 145, 70, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("gateway", "<b>OpenTelemetry Gateway / ADOT Collectors</b><br/>autoscaling on ECS / EKS / EC2<br/>buffer + retry · sampling · filtering<br/>resource enrichment · PII/secret filtering", 1750, 535, 200, 120, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("otel_security", "TLS / mTLS + IAM / network controls<br/>PrivateLink / VPC endpoints where practical", 1510, 690, 355, 65, card + "strokeColor=#8B5CF6;fillColor=#FFFFFF;")
    box("oam_sink", "<b>CloudWatch OAM Sink</b><br/>cross-account query/view<br/><i>source ownership retained</i>", 1400, 875, 195, 95, card + "strokeColor=#ED7100;fillColor=#FFF7ED;")
    aws("amp", "Amazon Managed Service<br/>for Prometheus (AMP)", "managed_service_for_prometheus", 1630, 870, 155, 70)
    box("traces", "<b>Central Trace Backend</b><br/>distributed + pipeline tracing<br/>service correlation · dependencies", 1820, 865, 190, 100, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    aws("grafana", "AWS Managed Grafana", "managed_grafana", 2050, 865, 145, 70)
    box("dashboards", "<b>Unified observability</b><br/>infrastructure · platform · application · lakehouse<br/>SLO / service health · pipeline health · alerts", 2215, 855, 270, 110, card + "strokeColor=#147EBA;fillColor=#FFFFFF;")
    box("alerting", "<b>Alerting + SLO / SLI</b><br/>Grafana · CloudWatch · AMP", 1650, 995, 185, 70, card + "strokeColor=#D13212;fillColor=#FEF2F2;")
    aws("sns", "Amazon SNS", "sns", 1870, 1000, 105, 60)
    box("itsm", "<b>Enterprise ITSM / ServiceNow</b><br/>incident management · operational response", 2010, 990, 260, 80, card + "strokeColor=#D13212;fillColor=#FEF2F2;")

    # Federated account A
    box("dlha", "Federated Data Lakehouse Account A", 280, 990, 1300, 700, boundary + "strokeColor=#2E8B57;fillColor=#F0FDF4;")
    box("lhvpc", "LAKEHOUSE VPC — PRIVATE SUBNETS", 310, 1050, 550, 300, group + "strokeColor=#2E8B57;fillColor=#ECFDF5;")
    box("a_attach", "TGW attachment<br/>route tables", 330, 1105, 125, 65, card + "strokeColor=#64748B;")
    box("a_net", "Security groups · private DNS<br/>Interface/Gateway endpoints + policies<br/>NAT only where required", 480, 1095, 220, 85, card + "strokeColor=#2E8B57;")
    aws("eks", "Amazon EKS<br/>applications", "eks", 330, 1225, 105, 60)
    aws("emr", "EMR / EMR Serverless<br/>Spark jobs", "emr", 455, 1225, 120, 60)
    aws("glue", "AWS Glue jobs", "glue", 595, 1225, 100, 60)
    aws("lambda", "AWS Lambda", "lambda", 715, 1225, 100, 60)
    box("platform", "<b>Data Lakehouse Services</b>", 890, 1050, 350, 300, group + "strokeColor=#2E8B57;fillColor=#FFFFFF;")
    box("storage", "<b>Storage / governance</b><br/>Amazon S3 Data Lake · Glue Data Catalog · Lake Formation", 910, 1100, 310, 60, card + "strokeColor=#2E8B57;")
    box("processing", "<b>Processing / query</b><br/>Glue · Athena · EMR · EMR Serverless · Lambda", 910, 1175, 310, 60, card + "strokeColor=#2E8B57;")
    box("aiml", "<b>AI / ML</b><br/>SageMaker · SageMaker Studio / Unified Studio", 910, 1250, 310, 60, card + "strokeColor=#2E8B57;")
    box("extra", "<b>Orchestration / runtime / data</b><br/>MWAA (Airflow) · Step Functions · EventBridge<br/>EKS / ECS · RDS / Aurora · DynamoDB · SQS / SNS", 1260, 1050, 285, 300, card + "strokeColor=#2E8B57;align=left;spacing=12;")
    box("sdk", "<b>OTel SDK / instrumentation</b><br/>Python · Java · Spark · pipelines<br/>Airflow DAGs · data quality · ingestion", 330, 1390, 250, 105, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("collector", "<b>ADOT / OTel Collector</b><br/>enrich: aws.account.id · aws.region · environment<br/>lakehouse · platform · service.name · application<br/>pipeline · job · dataset · data-product · team · tenant", 610, 1380, 350, 125, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("native", "<b>Local AWS-Native Observability</b><br/>CloudWatch metrics + logs · CloudTrail · AWS Config<br/>VPC Flow Logs · EventBridge / Health events<br/>service quotas · operational metrics · AWS API activity<br/><i>Telemetry remains owned in this source account</i><br/>OAM Source Link", 990, 1380, 350, 145, card + "strokeColor=#ED7100;fillColor=#FFF7ED;")
    box("local_logs", "<b>Local Log Analytics / Investigation Platform</b><br/>deep search · event correlation · troubleshooting<br/>pipeline failures · debugging · incident RCA", 610, 1550, 365, 100, card + "strokeColor=#D13212;fillColor=#FEF2F2;")
    box("local_sec", "IAM · KMS · Secrets Manager · SSM<br/>least privilege · encryption · cross-account roles", 1010, 1560, 330, 75, card + "strokeColor=#2E8B57;")

    # Repeated accounts
    box("dlhbn", "Federated Data Lakehouse Accounts B … N — Reusable Account Pattern", 1610, 1120, 910, 570, boundary + "strokeColor=#2E8B57;fillColor=#F0FDF4;")
    box("bnspaces", "<b>Dedicated workspaces</b><br/>workspace-dlh-b · workspace-dlh-dev/test/prod<br/>workspace-dlh-domain-a/b · workspace-dlh-n", 1640, 1180, 335, 90, card + "strokeColor=#2563EB;fillColor=#EFF6FF;")
    box("bnvpc", "<b>Lakehouse VPC per account</b><br/>private subnets · TGW attachment · private DNS<br/>security groups · endpoints · route tables", 2010, 1180, 470, 90, card + "strokeColor=#2E8B57;")
    box("bnservices", "<b>Reusable lakehouse platform</b><br/>S3 / Glue / Lake Formation · Athena / EMR / Lambda<br/>SageMaker · MWAA / Step Functions / EventBridge<br/>EKS / ECS · RDS / Aurora / DynamoDB · IAM / KMS / Secrets / SSM", 1640, 1300, 840, 105, card + "strokeColor=#2E8B57;")
    box("bnotel", "<b>OTel SDK → local ADOT Collector</b><br/>metadata enrichment · selected app logs<br/>private OTLP via TGW", 1640, 1440, 390, 90, card + "strokeColor=#8B5CF6;fillColor=#F5F3FF;")
    box("bnnative", "<b>Local CloudWatch / CloudTrail / Config</b><br/>OAM Source Link; source data remains local", 2060, 1440, 420, 90, card + "strokeColor=#ED7100;fillColor=#FFF7ED;")
    box("bnlogs", "<b>Local investigation platform</b><br/>deep log search · troubleshooting · RCA", 1640, 1560, 390, 80, card + "strokeColor=#D13212;fillColor=#FEF2F2;")
    box("bnsecurity", "KMS · IAM · endpoints · TLS/mTLS<br/>Secrets Manager · SSM · least privilege", 2060, 1560, 420, 80, card + "strokeColor=#2E8B57;")

    # Deployment lines
    edge("deploy_dlh", "oidc", "central_dlh", "#2563EB", label="workspace-central-dlh → deployment role", width=3, waypoints=[(2070, 375), (900, 375)])
    edge("deploy_obs", "oidc", "obs", "#2563EB", label="workspace-observability → deployment role", width=3)
    edge("deploy_a", "oidc", "dlha", "#2563EB", label="workspace-dlh-a → deployment role", width=3, waypoints=[(2350, 375), (2650, 375), (2650, 970), (1450, 970)])
    edge("deploy_bn", "oidc", "dlhbn", "#2563EB", label="workspace-dlh-b … n → deployment roles", width=3, waypoints=[(2400, 375), (2640, 375), (2640, 1100), (2300, 1100)])

    # Network topology
    edge("op_dx", "onprem", "dx", "#64748B", dashed=True, label="primary private connectivity", width=3)
    edge("op_vpn", "onprem", "vpn", "#64748B", dashed=True, label="secondary / fallback", width=2)
    edge("dx_dxgw", "dx", "dxgw", "#64748B", dashed=True, width=3)
    edge("dxgw_tgw", "dxgw", "tgw", "#64748B", dashed=True, width=3)
    edge("vpn_tgw", "vpn", "tgw", "#64748B", dashed=True, width=2)
    edge("tgw_a", "tgw", "a_attach", "#64748B", dashed=True, label="private TGW connectivity", width=3, bidi=True, waypoints=[(900, 630), (900, 970), (390, 970)])
    edge("tgw_bn", "tgw", "bnvpc", "#64748B", dashed=True, label="VPC attachments B … N", width=3, bidi=True, waypoints=[(900, 630), (900, 960), (2550, 960), (2550, 1225)])
    edge("tgw_obs", "tgw", "obsattach", "#64748B", dashed=True, label="Observability VPC attachment", width=3, bidi=True, waypoints=[(900, 620), (1340, 620)])
    edge("obs_net", "obsattach", "nlb", "#64748B", dashed=True, label="private routes", width=2)

    # OTel flow
    edge("app_sdk", "eks", "sdk", "#8B5CF6", label="application / platform telemetry", width=3)
    edge("sdk_col", "sdk", "collector", "#8B5CF6", label="OTel instrumentation", width=3)
    edge("col_logs", "collector", "local_logs", "#D13212", label="selected application logs", width=2)
    edge("col_nlb", "collector", "nlb", "#8B5CF6", label="OTLP — metrics / traces / selected application logs", width=4, waypoints=[(590, 1440), (250, 1440), (250, 930), (1350, 930), (1350, 590)])
    edge("bnotel_nlb", "bnotel", "nlb", "#8B5CF6", label="private OTLP via TGW", width=4, waypoints=[(1600, 1485), (1350, 1485), (1350, 590)])
    edge("nlb_gateway", "nlb", "gateway", "#8B5CF6", label="OTLP TLS/mTLS", width=4)
    edge("gateway_amp", "gateway", "amp", "#8B5CF6", label="Application &amp; platform metrics", width=3)
    edge("gateway_traces", "gateway", "traces", "#8B5CF6", label="traces", width=3)

    # Native and query flows
    edge("native_oam", "native", "oam_sink", "#ED7100", dashed=True, label="AWS native telemetry — shared/query via OAM", width=3, waypoints=[(1370, 1450), (1370, 925)])
    edge("bnnative_oam", "bnnative", "oam_sink", "#ED7100", dashed=True, label="OAM source links", width=3, waypoints=[(2500, 1480), (2550, 1480), (2550, 1080), (1500, 1080)])
    edge("oam_grafana", "oam_sink", "grafana", "#147EBA", label="CloudWatch cross-account query", width=2)
    edge("amp_grafana", "amp", "grafana", "#147EBA", label="PromQL", width=2)
    edge("traces_grafana", "traces", "grafana", "#147EBA", label="trace query / links", width=2)
    edge("grafana_dash", "grafana", "dashboards", "#147EBA", width=3)
    edge("grafana_alert", "grafana", "alerting", "#D13212", label="rules / SLO breach", width=3)
    edge("amp_alert", "amp", "alerting", "#D13212", width=2)
    edge("alert_sns", "alerting", "sns", "#D13212", width=3)
    edge("sns_itsm", "sns", "itsm", "#D13212", label="notify / create incident", width=3)

    # Legend and review notes
    box("legend", "<b>LEGEND</b><br/><font color='#2563EB'>━━▶</font> CI/CD / Terraform deployment &nbsp;&nbsp; <font color='#8B5CF6'>━━▶</font> OpenTelemetry / OTLP &nbsp;&nbsp; <font color='#ED7100'>┄┄▶</font> CloudWatch OAM sharing/query &nbsp;&nbsp; <font color='#64748B'>┄┄▶</font> TGW / private network &nbsp;&nbsp; <font color='#D13212'>━━▶</font> alerting / investigation<br/><b>Boundaries:</b> <font color='#ED7100'>orange = Central DLH</font> · <font color='#147EBA'>blue = Central Observability</font> · <font color='#2E8B57'>green = Federated DLH</font> &nbsp; | &nbsp; All objects, labels, boundaries, and connectors are editable.", 280, 1755, 2240, 90, note + "fontSize=13;verticalAlign=middle;")

    ET.indent(mxfile, space="  ")
    OUT.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(mxfile, encoding="unicode") + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

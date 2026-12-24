# DPE documentation

DPE (Data Platforms Engine) v0.1.0-pilot is proprietary software owned by KJC InfoTech Limited. This index lists the
documentation in reading order.

## 1. Understand the product

1. [Product overview](product/overview.md): what DPE does, who it is for, what is validated and what is preview.
2. [Concepts and glossary](product/concepts.md): tenant, workspace, project, environment, blueprint, run, approval.
3. [Known limitations](product/known-limitations.md) and the [FAQ](product/faq.md).

## 2. Use the console, by role

- [Tenant admin guide](product/tenant-admin-guide.md)
- [Builder guide](product/builder-guide.md)
- [Approver guide](product/approver-guide.md)
- [Viewer guide](product/viewer-guide.md)
- [Console tour](product/console-tour.md)

## 3. Install and run the pilot

- Install: [Kubernetes with Helm](install/kubernetes.md), [single host with docker-compose](install/compose.md),
  [self-managed VMs](install/vm.md).
- AWS pilot kit: [index](pilot/README.md), [prerequisites](pilot/prerequisites.md),
  [state bootstrap](pilot/state-bootstrap.md), [guide](pilot/guide.md),
  [validation checklist](pilot/validation-checklist.md),
  [rollback and teardown](pilot/runbook-rollback-teardown.md).
- [Release notes](release/0.1.0-pilot.md) and [operator runbooks](operations/runbooks.md).

## 4. Architecture

- [Overview](architecture/overview.md), [components](architecture/components.md),
  [tenancy](architecture/tenancy.md), [security](architecture/security.md),
  [deployment](architecture/deployment.md), [data flows](architecture/data-flows.md).
- [Architecture decision records](architecture/decisions/README.md).
- [Known differences from the spec](architecture/known-differences-from-spec.md).
- [Security model](security-model.md).

## 5. API and contracts

- [API reference](api/README.md) (routes by area, with a [static HTML reference](api/index.html)), generated from
  [rest-api-v1.yaml](contracts/rest-api-v1.yaml).
- [Contracts](contracts/README.md): provider, repository, observability gateway, agent protocol, tenancy, state
  backend, governance and connector contracts.

## 6. Development

- [Continuous integration](development/ci.md), [security and governance](development/security-and-governance.md),
  [parallel workstreams](delivery/parallel-workstreams.md).

## Earlier documents

These predate v0.1.0-pilot. The pages above replace them where they differ: [architecture.md](architecture.md),
[product-architecture.md](product-architecture.md), [agent-architecture.md](agent-architecture.md),
[vision.md](vision.md), [configuration.md](configuration.md), [api.md](api.md), [frontend.md](frontend.md),
[runbook.md](runbook.md).

## Maintaining these pages

- `python scripts/docs_tools.py build-api` regenerates `docs/api/`. CI fails when it is out of date.
- `python scripts/docs_tools.py footers` writes the copyright footer, taken from `dpe.notice`, into each docs index.
- `python scripts/docs_tools.py check` verifies that every route named in `docs/api`, `docs/architecture` and
  `docs/product` is in `rest-api-v1.yaml`, that every `DPE_*` setting named there is in `.env.example`, and that
  each docs index carries the footer.

---

*DPE (Data Platforms Engine). Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.*

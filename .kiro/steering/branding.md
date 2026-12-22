---
inclusion: fileMatch
fileMatchPattern: ["frontend/**", "branding/**", "LICENSE"]
---

# KJC InfoTech branding and license notice

DPE is **proprietary software owned by KJC InfoTech Limited**. Source may be visible, but no right to use, copy, modify or distribute exists without written permission from KJC InfoTech Limited.

## Identity

- Company name: KJC InfoTech Limited. Product name: DPE (Data Platforms Engine). Use these exactly.
- Single asset location: `branding/` (KJC InfoTech logo as SVG in light and dark variants, favicon set, color palette, `branding/README.md` usage rules). The frontend imports assets from there. Do not copy or recolor logos elsewhere, and do not invent logos.
- Branding surfaces: sign-in page, header (logo plus tenant badge), favicon and page title, about dialog (version and notice), footer, exported documents.

## Copyright notice

- Generate the copyright line only through the single `notice()` helper. Use it in the UI footer and about dialog, implementation packages, evidence bundles, handover reports and API docs. Do not hand-write the line.
- The notice names KJC InfoTech Limited as owner. Never attribute ownership to an individual, and never describe DPE as open source.

## License rules

- `LICENSE` is the proprietary license, in the same form as DataObs. Do not replace it with an open-source license or restore the earlier MIT text. Copies released earlier under MIT keep their terms. The owner should confirm the change with legal counsel before publishing.
- `pyproject.toml` and `frontend/package.json` declare license as proprietary with the owner.
- `NOTICE` and `THIRD_PARTY_LICENSES.md` list dependencies. New dependencies must have a license on the approved allowlist. CI fails otherwise.
- Do not add third-party branding or other organizations' logos to the UI without approval.
- Branding and license files belong to WS10 (Quality, delivery, licensing, branding). WS9 consumes them and does not edit them.

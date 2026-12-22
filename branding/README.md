# KJC InfoTech branding for DPE

This folder is the single source of KJC InfoTech brand assets for DPE. Every surface (frontend, exported documents, API docs) uses these files. Do not copy, recolor or redraw them elsewhere.

DPE (Data Platforms Engine) is proprietary software owned by KJC InfoTech Limited.

## Files

| File | Use |
|---|---|
| `logo-kjc-infotech-light.svg` | Logo on light backgrounds (header, sign-in, documents) |
| `logo-kjc-infotech-dark.svg` | Logo on dark backgrounds |
| `favicon.svg` | Browser favicon and app icon |
| `tokens.json` | Brand fonts and color tokens for the light and dark themes |

These are first-version placeholder marks drawn for DPE. Replace them with the official KJC InfoTech artwork when it is available, keeping the same file names.

## Naming

- Company: **KJC InfoTech Limited**. Short form in UI: **KJC InfoTech**.
- Product: **DPE** (Data Platforms Engine).
- Never describe DPE as open source, and never attribute ownership to an individual.

## Usage rules

- Keep clear space around the logo of at least half the mark's height.
- Minimum logo height: 24 px on screen. Use `favicon.svg` below that.
- Use the light logo on `bg`/`surface` of the light theme, and the dark logo on the dark theme.
- Do not stretch, rotate, outline, add shadows or change the colors of the logo.
- Tenant logos may appear next to the KJC InfoTech logo (tenant badge), never replacing it.
- Do not add third-party logos to the UI without approval.

## Colors

All text and status colors in `tokens.json` meet WCAG 2.1 AA contrast (at least 4.5:1) against the theme's `bg` and `surface`. `tests/test_branding.py` checks this. Health colors always come with a text label, so color is never the only signal.

## Copyright notice

Generate the copyright line with `dpe.notice.notice()` (Python) or the frontend equivalent that reads the same text. Do not hand-write it.

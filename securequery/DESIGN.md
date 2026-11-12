---
name: SecureQuery
description: Calm, lavender-tinted clinical data workbench with a single purple accent.
colors:
  primary: "#4e2a84"
  primary-deep: "#3b1f66"
  primary-tint: "#f4f0fa"
  primary-edge: "#c9b8e6"
  sidebar-bg: "#f3effa"
  sidebar-edge: "#e4deee"
  surface: "#ffffff"
  surface-muted: "#f7f6fa"
  border: "#e6e4eb"
  ink: "#1c1a22"
  ink-strong: "#3d3a45"
  ink-soft: "#55525e"
  ink-muted: "#6b6875"
  info: "#2a78d6"
  success: "#15803d"
  warning: "#d97706"
  danger: "#b91c1c"
typography:
  body:
    fontFamily: "IBM Plex Sans, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
  title:
    fontFamily: "IBM Plex Sans, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
  label:
    fontFamily: "IBM Plex Sans, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 500
  code:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "13px"
    fontWeight: 400
rounded:
  sm: "4px"
  md: "6px"
  lg: "8px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.primary}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
    padding: "12px"
  sidebar:
    backgroundColor: "{colors.sidebar-bg}"
    width: "240px"
---

# Design System: SecureQuery

## Overview

**Creative North Star: "The Quiet Lab Bench"**

A working surface for repeated analysis: pale lavender chrome, white work areas, ink-dark text and one purple accent. The data is the content; the interface stays out of its way. Density is moderate and screens are scanned, not browsed.

Brand shows in small, precise details: the purple focus ring, selected states, primary actions and a tinted sidebar. Nothing decorative competes with tables, SQL and charts.

**Key Characteristics:**
- One accent (purple) on a cool, lavender-tinted neutral set.
- Flat, border-defined surfaces; no shadows at rest.
- IBM Plex Sans for UI, Plex Mono for SQL, Python and identifiers.
- Operate-mode density: 12-15px text, compact controls with 36px+ hit areas.

## Colors

Restrained palette: a violet accent, tinted neutrals, and four semantic colours reserved for status.

### Primary
- **Brand Violet** (#4e2a84): primary actions, selected state, focus ring, active nav, links.
- **Deep Violet** (#3b1f66): hover and pressed state of primary.
- **Lilac Wash** (#f4f0fa): selected row or option fill, hover fill for secondary buttons.
- **Lilac Edge** (#c9b8e6): hover border on interactive outlines.

### Secondary
- **Chart Blue** (#2a78d6): data-link actions such as Run, and chart series.

### Neutral
- **Lavender Rail** (#f3effa) with **Rail Edge** (#e4deee): sidebar background and its dividers.
- **Paper White** (#ffffff) and **Mist** (#f7f6fa): work surfaces and muted wells.
- **Hairline** (#e6e4eb): borders on cards, inputs, tables.
- **Ink** (#1c1a22), **Ink Strong** (#3d3a45), **Ink Soft** (#55525e), **Ink Muted** (#6b6875): text from headings down to secondary captions (Ink Muted is the lightest permitted for text on white).

### Status
Success #15803d, warning #d97706, danger #b91c1c; each is paired with a label or icon, never colour alone.

### Named Rules
**The One Voice Rule.** Purple marks what is selected, primary or focused. If it appears everywhere it means nothing.

**The Never-Colour-Alone Rule.** Status always carries text (and a dot or icon), so it survives colour blindness and greyscale.

## Typography

**UI Font:** IBM Plex Sans (system-ui fallback)
**Code Font:** IBM Plex Mono (ui-monospace fallback)

**Character:** neutral and technical, with a humanist edge; tabular numerals in tables.

### Hierarchy
- **Title** (600, 15px, 1.3): sidebar brand, view headings.
- **Body** (400, 15px, 1.5): default text.
- **Control** (500-600, 13px): button and option labels in dense panels.
- **Label** (500, 12px): status pills, field captions, helper text. 12px is the floor.
- **Code** (400, 13px, mono): SQL, Python, IDs.

### Named Rules
**The 12px Floor Rule.** No text under 12px.

## Layout

Fixed left sidebar (240px at lg, 64px icon rail below) beside a scrolling main area. Content sits on white; groups are separated by hairlines and 12-24px gaps rather than boxes. Spacing steps: 4, 8, 12, 16, 24. The sidebar's lower block (model provider) is hidden below lg.

## Elevation & Depth

Flat. Depth comes from tonal layering (lavender rail, white surface, mist wells) and 1px hairlines. Shadows are not used at rest; reserve them for floating layers such as menus and popovers.

## Shapes

Soft but not round: 8px for cards and panels, 6px for controls and rows, 4px for small chips, full radius for status pills and radio dots. Borders are 1px; selected items switch the border to violet and fill with Lilac Wash.

## Components

### Buttons
- **Shape:** 6px radius, 1px border, min height 36px in dense panels.
- **Primary:** Brand Violet fill, white text; hover Deep Violet.
- **Secondary:** white fill, violet 1px border and text; hover Lilac Wash.
- **Focus:** global 2px violet outline, 2px offset. **Disabled:** 60% opacity, wait cursor while busy.

### Option rows (radio-style selectors)
- 6px radius, 1px Hairline border, 10px/8px padding, name (13px, 500) over caption (12px, Ink Muted).
- Selected: violet border, Lilac Wash fill, filled violet radio dot.

### Status pill
- Full radius, 12px label, tinted fill per state (grey, amber, green, red) with a 6px dot.

### Cards / Containers
- 8px radius, 1px Rail Edge or Hairline border, white fill, 12px padding. Never nest cards.

### Navigation
- Sidebar items 8px radius, 15px text; active item white with violet emphasis; icon-only rail below lg.

### Code surfaces
- Themed via CSS variables (GitHub Light, Dark+); Plex Mono; token colours from the chosen theme.

## Do's and Don'ts

### Do:
- **Do** use Brand Violet only for selected, primary and focused states.
- **Do** keep every control keyboard-reachable with the global violet focus ring.
- **Do** pair status colours with text.
- **Do** keep text at 12px or larger and body copy at 4.5:1 contrast or better.
- **Do** respect `prefers-reduced-motion`.

### Don't:
- **Don't** add shadows, gradients or glass to resting surfaces.
- **Don't** nest cards or use colour-only status.
- **Don't** use grey text lighter than #6b6875 on white.
- **Don't** put patient values in model-facing UI copy; the privacy line says the model sees the question and schema, not rows.

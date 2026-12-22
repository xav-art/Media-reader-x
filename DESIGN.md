# Design context

This file tells the `ui-design` skill how Media Reader x looks and speaks. Read it before every design task.

## Audience and job

- **Users**: Xavier and colleagues on locked-down Windows 10/11 work PCs, mouse and keyboard, 1080p to 4K screens.
- **Main task**: open a photo or video that Windows cannot open, look at it, check its details, move to the next file.
- **Surface job**: operate. Speed and scanning come first. The photo or video is the focal point; chrome stays quiet.

## Direction

- **Mood**: restrained, exact, technical.
- **References**: Windows Photos (calm canvas), IrfanView and JPEGView (keyboard-first speed).
- **Avoid**: gradients, glow, glass effects, text-only toolbars, emoji, neutral grey that ignores the brand ink.

## Tokens

Defined in code in `src/mediareaderx/theme.py`. Change them there and here together.

```css
:root {
  /* Brand, from the "Pixel x" icon */
  --ink: #1C2540;      /* icon tile; every surface is tinted toward it */
  --coral: #FF7A59;    /* the one accent: primary button, checked box, selected row */
  --teal: #3CC8B4;     /* icon only (photo diagonal); not a UI state colour */
  --ivory: #FFF6EC;    /* icon only (play pixel) */

  /* Space: 4 px scale */
  --space-1: 4px; --space-2: 8px; --space-3: 12px; --space-4: 16px; --space-6: 24px; --space-8: 32px;

  /* Shape */
  --radius-control: 6px;  /* buttons, fields */
  --radius-card: 8px;     /* thumbnails, recent files */
}
```

| Token | Dark | Light | Use |
|---|---|---|---|
| `canvas` | `#0D1222` | `#E7EAF1` | Behind the photo, the thumbnail strip |
| `base` | `#11172A` | `#FFFFFF` | Lists, empty checkboxes |
| `surface` | `#171E31` | `#F6F7FA` | Window, bars, metadata panel |
| `raised` | `#212A42` | `#FFFFFF` | Buttons, fields, menus, cards, tooltips |
| `hover` | `#2A3450` | `#E9ECF3` | Pointer over a control |
| `pressed` | `#34405F` | `#DCE1EB` | Pressed, or a tool that is on |
| `border` | `#262F4A` | `#D9DEE8` | Dividers |
| `outline` | `#6E7A99` | `#78829A` | Edges of controls, scrollbar (3:1) |
| `track` | `#4A5675` | `#A9B1C2` | The part of a slider still to come |
| `tile` | `#2A3450` | `#DCE1EB` | A thumbnail that still loads |
| `text` | `#E8ECF4` | `#1C2540` | Text, icons |
| `muted` | `#98A2B8` | `#566079` | Property names, status bar, hints (4.5:1) |
| `disabled` | `#6B7590` | `#8E97AA` | Controls that do not apply now |
| `ring` | `#FF7A59` | `#D9512D` | The open thumbnail, focus, slider fill (3:1; coral is only 2.6:1 on white) |
| `link` | `#FF9A80` | `#B23A19` | Links |

A test checks these contrast ratios. With a Windows contrast theme, the app uses the colours of Windows and no
stylesheet.

## Components

- **Toolbar**: icon-only line icons (`icons.py`, 24 px grid, 1.8 stroke), 20 px, tooltip = name + shortcut.
  Tools that do not apply to the open file are hidden, not greyed out.
- **Thumbnail strip**: no title bar, 3 px `ring` on the open file, 8 px scrollbar. A file with no preview shows the
  problem icon, so it does not look as if it still loads.
- **Metadata panel**: 300 px by default, property names in `muted`, long values elide in the middle.
- **Video bar**: line icons only (never Qt's standard icons), the track shows the played part in `ring`.
- **Start screen**: one primary button, then up to 6 recent files as cards (picture, name, folder).
- **Message page**: problem icon, one sentence, and only the actions that are possible now.
- **Primary button**: coral, one for each screen or dialog.
- **Stylesheet**: one, in `theme.py`, with token values. Do not use `palette(...)` in it: Qt keeps the old colours
  after a live theme switch. Set an object name before the widget joins its parent, or the rule does not apply.

## Motion

- **Level**: none. The app shows content instantly.

## Voice

UI text follows ASD-STE100 and the Google developer documentation style (see the skill's `ui-copy.md`).

- **Product terms**: "file" (never "item" or "asset"), "Recycle Bin" (never "trash"), "Live Photo", "thumbnail strip",
  "metadata panel", "Save a copy". Errors name the app: "Media Reader x cannot open this image."
- **Languages**: English only.

## Exceptions

- Qt Fusion, not native Windows styling: it gives the same look on every PC and supports the brand dark palette.

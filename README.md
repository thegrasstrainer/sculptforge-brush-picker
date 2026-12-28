# Brush Picker for SculptForge

A pie-style brush picker for SculptForge on Windows. SculptForge's radial menus hold 8 brushes each; Brush Picker puts as many brushes as you like in a ring around the cursor, each with a rendered thumbnail and its name below.

![Brush Picker open over a model in SculptForge, with the Clay slot highlighted under the pointer](screenshots/brush-picker-in-sculptforge.jpg)

- **Hold to pick:** hold the key, point at a brush, let go. Let go over empty space to close without changing brush.
- **Tap and click:** tap the key quickly without moving the pointer and the picker stays open for a normal click.
- **Any brush:** your own library brushes, the built-in pack and the core brushes (Standard, Clay, Move, Smooth…).
- **Thumbnails:** each brush is rendered on a sphere by SculptForge's own headless renderer, in the background.
- **Adjustable:** size, transparency, one ring or several.
- **No dependencies:** a single Python file that uses only the standard library (ctypes and Win32/GDI+).

## Requirements

- Windows 10 or 11
- SculptForge with Python scripting (tested with 0.16.14 and a build of 0.16.26)

## Install

1. Turn on Python scripting in **Edit > Preferences > Scripts**.
2. Copy `brush_picker.py` (and, if you like, `brush_picker_LICENSE.txt`) into your SculptForge scripts folder, usually `Documents\SculptForge\Scripts`.
3. Run it once from **File > Script > brush_picker**.
4. To load it every time SculptForge starts, tick **Run at start-up** for it in **Edit > Preferences > Scripts** and click **Trust this version**. SculptForge asks you to trust the script again whenever the file changes.
5. Give **Brush Picker** a key in **Edit > Preferences > Hotkeys** (for example `T`), or put it in a radial menu slot in **Edit > Preferences > Input > Radial Menus**.

## Use

<img src="screenshots/brush-picker-closeup.jpg" alt="Close-up of the Brush Picker: eleven brushes on one ring with thumbnails and names, Clay highlighted" width="420">

| Do this | Result |
| --- | --- |
| Hold the key, point at a brush, let go (a quick flick works too) | Switches to that brush and closes the picker |
| Let go over empty space or a dimmed slot | Closes without changing brush |
| Tap the key (under a quarter second, pointer still) | Picker stays open; click a brush |
| Press the key again while the picker is open | Works like holding it: letting go picks a brush or closes |
| Esc, right click, the centre button, or a click outside | Closes the picker |

The **Brush Picker** panel (**File > Script > Brush Picker**) has these buttons:

- **Edit brush list:** opens `brush_picker.json` in your text editor.
- **Reload brush list:** reads the file again.
- **Add every library brush** and **Add core brushes:** append those to the list.
- **Reset to default list:** goes back to the default list.
- **Undo last list change:** restores the list from before the last change.
- **Rebuild thumbnails:** renders the thumbnails again, for example after you change a brush's recipe.

## Settings

Settings and the brush list live in `brush_picker.json` next to the script. It's created on first run, and the picker reads it each time it opens.

```json
{
  "item_size": 25,
  "single_ring": true,
  "opacity": 75,
  "thumbnails": true,
  "hold_to_pick": true,
  "brushes": ["Standard", "Clay", "Clay Block", "Move", "Smooth", "Inflate", "Pinch", "Flatten", "Crease"]
}
```

| Key | Meaning |
| --- | --- |
| `brushes` | Brush names in order: library brushes and core brushes |
| `item_size` | Thumbnail diameter in pixels at 100% Windows scaling |
| `single_ring` | `true` puts every brush on one ring, which grows to fit; `false` stacks rings |
| `opacity` | Picker transparency, 10–100 (percent) |
| `thumbnails` | `false` shows plain circles with the name inside |
| `hold_to_pick` | `false` turns off hold-and-release (tap and click only) |

The default list also includes **Broad Relax** and **Soft Pinch**, two custom library brushes. If you don't have them, they show dimmed: remove them from the list or install your own brushes with those names.

## Core brushes and hotkeys

SculptForge has no script command for selecting core brushes, so for those the picker presses the brush's keyboard shortcut for you. It uses your binding from **Preferences > Hotkeys**, or the Blender key style's default when you haven't set one:

| Brush | Default key |
| --- | --- |
| Standard | V |
| Clay Block | C |
| Move | G |
| Smooth | S |
| Inflate | I |
| Pinch | P |
| Flatten | Shift+T |
| Crease | Shift+C |
| Tendril | K |

Other core brushes (Clay, Sharp Crease, Trim, Layer, Nudge, Cloth, Elastic Tendril, KelvinGrab, KelvinScale, KelvinTwist, Morph) have no default key. They show dimmed until you give them one in **Preferences > Hotkeys**. Unused keys such as F13–F24 work well.

## Troubleshooting

- **Core brushes don't switch:** if the script console's input line has the keyboard, it takes the keypress instead. Close the console.
- **No thumbnails:** they render in the background the first time; a brush shows its initials until its thumbnail is ready. Thumbnails need `sculptforge-cli.exe` from the SculptForge install.
- **Picker doesn't load at start-up:** click **Trust this version** in **Edit > Preferences > Scripts** after installing or updating the file.

## License

[CC0 1.0 Universal](LICENSE): public domain. Use, change and share it however you like; no attribution needed.

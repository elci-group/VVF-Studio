# PS4 editor preview (static)

A PS4 homebrew package that shows the editor screen from `scenes/editor.gscene`. It is a **non-functional picture**: Paella's `pollo-static/1` runtime draws boxes and text, the D-pad moves focus, and buttons only log a trace line. No editing, media, or playback runs on the console.

Regenerate and build:

```sh
python3 tools/ps4_editor_preview.py
paella build ps4/editor-preview --target ps4 --format pkg --profile release --out ps4/editor-preview/dist
```

`app.gscene` and `icon0.png` are generated; edit the generator or the source scene rather than these files. The generator gives every element an authored `id`, rewrites pixel geometry as proportional (`position_p`/`extent_p`, `text-size-p`, `stroke-width-p`), and turns `@input` fields into plain cells. Pollo always draws text in black and Paella refuses `contrast-sky`, so the button fills are lighter tints of the desktop colours, the program monitor drops its placeholder text, and the status lines are highlighted notices.

`paella-identity.lock` records the package identity (`IV0000-VVFS00001_00-VVFSTUDIOPREVIEW`); commit it. Paella packages have not yet been qualified on hardware.

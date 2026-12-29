# Sakura avatar import requirements

Preserve automatic expression import in Companion and standalone VTuber. Apply the same rules to every model, including local folders, extracted packages and cloud downloads. Never branch on a particular filename, character or language.

- Live2D packages must keep the original relative paths, Unicode names, Cubism manifest, rig, textures, physics, expression files, motions and .vtube.json profiles. Match the profile to its .model3.json. Do not mix profiles across variants or follow references outside the package. Discover .exp3.json files even if omitted from the manifest. Preserve authored names, enabled expression and motion shortcuts, modifier combinations, reset and idle where supported. Keep manual Sakura overrides. A profile alone cannot recreate missing artwork or expressions.
- VRM 0.x and 1.0 must preserve authored preset and custom expression clips. Keep the mouth fallback when the model has no authored visemes.
- PMX character imports must retain named mesh morphs and their weights. Only thumbnail imports may discard morphs. Test non-Latin names. Do not equate vertex morphs with all PMX group, material, UV or bone morphs.
- In both apps, keep Model Settings → Expressions & hotkeys discoverable, searchable and usable. Check count, activation, shortcut, reset, persistence and switching models. A missing optional profile must not prevent a model loading. Do not run external commands from profiles.

Run Unity EditMode tests matching AvatarContract and Live2DProfileUsesModelFolder. For the AvatarContractLocal3DImports PlayMode test set SAKURA_TEST_EXPRESSION_VRM and SAKURA_TEST_EXPRESSION_PMX to trusted local files with known expressions. Verify a complete Live2D package with and without a VTube Studio profile. Report skipped checks and any unsupported formats explicitly.

PMX stability check: for a trusted fixture with a zero-radius dynamic chest sphere, also set SAKURA_TEST_PMX_PHYSICS=1. Verify the local anchor and rotation for at least 180 frames and four seconds. Keep saved user freezes, model source data and joint indices intact. Reapply verified repair settings on load and keep original values for Undo.

## Sakura mascot release boundary

Keep the website demo at the 4K model in Sakura-website commit b01fc1b. Never sync app exports into public/demo-assets/sakura-mascot. The expanded outfits and accessories belong in the 3.2 Unity app package, including its 4K device fallback. Keep DeepSeek-chan local. Change the demo model only when the owner explicitly requests a new web version.

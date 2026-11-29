# Publishes the background remover that Ducky's Clip Organizer downloads on first use: the worker exe and the models.
# Only needed when bgremove.py or a model changes. Raise TAG in backgrounds.py first, so updated copies of the
# app fetch the new worker. Needs .venv-bg (onnxruntime-directml, numpy, pillow, pyinstaller) and the three
# tools/birefnet-*-fp16.onnx files (BiRefNet general, matting and portrait, MIT, converted to half precision).
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$tag = (Select-String -Path backgrounds.py -Pattern "^TAG = '([\w.-]+)'").Matches[0].Groups[1].Value
$models = 'general', 'matting', 'portrait' | ForEach-Object { "tools/birefnet-$_-fp16.onnx" }
$models | ForEach-Object { if (-not (Test-Path $_)) { throw "$_ is missing." } }
& .\.venv-bg\Scripts\python.exe -m PyInstaller --noconfirm --onefile --console --name BackgroundRemover --distpath dist `
    --workpath build/bgremove --specpath build/bgremove --exclude-module onnx --exclude-module onnxconverter_common `
    --exclude-module tkinter bgremove.py
if ($LASTEXITCODE -ne 0) { throw 'Worker build failed.' }
$commit = git rev-parse HEAD
if (-not (git branch -r --contains $commit)) { throw 'Push this commit to GitHub first (git push origin <branch>).' }
gh release create $tag 'dist/BackgroundRemover.exe' @models -R CerealAmba10/resolve-audio-sections --target $commit --latest=false `
    --title "Clip Organizer background remover ($tag)" `
    --notes "Downloaded by Ducky's Clip Organizer the first time Backgrounds is used. The models are BiRefNet (general, matting, portrait) by ZhengPeng7, MIT license: https://github.com/ZhengPeng7/BiRefNet"
if ($LASTEXITCODE -ne 0) { throw 'Creating the GitHub release failed.' }
Write-Host "Released $tag."

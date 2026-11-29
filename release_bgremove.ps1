# Publishes the background remover that Ducky's Clip Organizer downloads on first use: the worker exe and the model.
# Only needed when bgremove.py or the model changes. Raise TAG in backgrounds.py first, so updated copies of the
# app fetch the new files. Needs .venv-bg (onnxruntime-directml, numpy, pillow, pyinstaller) and
# tools/birefnet-matting-fp16.onnx (BiRefNet matting, MIT, converted to half precision).
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$tag = (Select-String -Path backgrounds.py -Pattern "^TAG = '([\w.-]+)'").Matches[0].Groups[1].Value
$model = 'tools/birefnet-matting-fp16.onnx'
if (-not (Test-Path $model)) { throw "$model is missing." }
& .\.venv-bg\Scripts\python.exe -m PyInstaller --noconfirm --onefile --console --name BackgroundRemover --distpath dist `
    --workpath build/bgremove --specpath build/bgremove --exclude-module onnx --exclude-module onnxconverter_common `
    --exclude-module tkinter bgremove.py
if ($LASTEXITCODE -ne 0) { throw 'Worker build failed.' }
$commit = git rev-parse HEAD
if (-not (git branch -r --contains $commit)) { throw 'Push this commit to GitHub first (git push origin <branch>).' }
gh release create $tag 'dist/BackgroundRemover.exe' $model -R CerealAmba10/resolve-audio-sections --target $commit --latest=false `
    --title "Clip Organizer background remover ($tag)" `
    --notes "Downloaded by Ducky's Clip Organizer the first time Backgrounds is used. The model is BiRefNet (matting) by ZhengPeng7, MIT license: https://github.com/ZhengPeng7/BiRefNet"
if ($LASTEXITCODE -ne 0) { throw 'Creating the GitHub release failed.' }
Write-Host "Released $tag."

The Windows installer could NOT be built or tested here (development environment is Linux). These scripts are a starting
point: run `build_windows.bat` on Windows, test the frozen app (Streamlit + Cartopy + georinex packaging often needs
`--collect-all`/hidden-import tweaks), then compile `DEVS.iss` with Inno Setup 6.

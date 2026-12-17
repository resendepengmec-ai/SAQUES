# PyInstaller (rodar no Windows 10/11 x64):  pyinstaller packaging/saques.spec --noconfirm
# sounddevice já traz a DLL do PortAudio com WASAPI e WDM-KS para Windows.
from PyInstaller.utils.hooks import collect_data_files
a = Analysis(['../main.py'], pathex=['..'],
             datas=[('../assets', 'assets')] + collect_data_files('_sounddevice_data'),
             hiddenimports=['_sounddevice_data'],
             excludes=['tkinter', 'matplotlib', 'PySide6.QtWebEngineCore', 'PySide6.Qt3DCore'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='SAQUES', console=False,
          icon=None, version=None)
coll = COLLECT(exe, a.binaries, a.datas, name='SAQUES')

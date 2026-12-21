; Script de Inno Setup 6 para generar LawInspector_Setup.exe (instalador sin permisos de administrador)

#define MyAppName "LawInspector"
#define MyAppVersion "1.1.1"
#define MyAppPublisher "LawInspector"
#define MyAppExeName "LawInspector.exe"

[Setup]
AppId={{8F9E72D1-4B74-4E8D-9C28-39B2D90A1F44}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
AllowNoIcons=yes
OutputDir=output
OutputBaseFilename=LawInspector_Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo de LawInspector y Carpeta de Expedientes en el Escritorio"; GroupDescription: "Accesos directos:"; Flags: checkedonce

[Dirs]
Name: "{%USERPROFILE}\LawInspector"
Name: "{%USERPROFILE}\LawInspector\data"
Name: "{%USERPROFILE}\LawInspector\Expedientes"
Name: "{%USERPROFILE}\LawInspector\Expedientes\Expediente Extincion de Dominio"

[Files]
; Ejecutable compilado y librerias (incluyendo RapidOCR + frontend)
Source: "dist\LawInspector\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Base de datos pre-procesada (OCR + Cronologia IA 368 actuaciones) solo si el usuario no tiene una ya creada
Source: "..\data\expedientes.sqlite3"; DestDir: "{%USERPROFILE}\LawInspector\data"; Flags: onlyifdoesntexist
Source: "..\data\historia_del_expediente.md"; DestDir: "{%USERPROFILE}\LawInspector\data"; Flags: onlyifdoesntexist
; Configuracion inicial de Gemini (sin sobrescribir si el usuario ya guardo su clave en Configuracion)
Source: "build\config.env"; DestDir: "{%USERPROFILE}\LawInspector"; Flags: onlyifdoesntexist
; Guia rapida dentro de la carpeta donde el abogado debe copiar la carpeta del expediente
Source: "LEEME_PON_AQUI_LOS_PDFS.txt"; DestDir: "{%USERPROFILE}\LawInspector\Expedientes"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Carpeta de Expedientes LawInspector"; Filename: "{%USERPROFILE}\LawInspector\Expedientes"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autodesktop}\Carpeta de Expedientes LawInspector"; Filename: "{%USERPROFILE}\LawInspector\Expedientes"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir {#MyAppName} al finalizar"; Flags: nowait postinstall skipifsilent

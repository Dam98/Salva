"""Script PC-DMIS BASIC (.bas) che crea e salva il programma .PRG dentro PC-DMIS.

Il formato .PRG è binario e proprietario: nessun programma esterno lo può scrivere. Lo crea
PC-DMIS stesso eseguendo questo script, che usa l'interfaccia di automazione documentata da
Hexagon (PartPrograms.Add, Commands.Add, FeatCmd, AlignCmnd, DimensionCmd, PutText).

Lo script rispetta la sintassi documentata da Hexagon per PC-DMIS BASIC (Cypress Enable):
dichiarazioni a livello di modulo, subroutine helper riusabili (solo tipi di parametro
documentati: String, Integer, Double, Long), sequenza dei comandi suddivisa in blocchi di
dimensione contenuta (`Sub Blocco1`..`BloccoN` chiamati da `Sub Main`) così nessuna singola
procedura cresce senza limite, nessuna etichetta né salto, solo funzioni dell'elenco ufficiale.
Ogni comando è protetto da `On Error Resume Next`; avanzamento, errori e note sono scritti
progressivamente nel file `.alinea.log` accanto al `.PRG` (mantenendo limitato il buffer in
memoria per il riepilogo finale).
"""
from __future__ import annotations

from .geom import fmt

AXIS_PCD = {"XPLUS": "PCD_XPLUS", "XMINUS": "PCD_XMINUS", "YPLUS": "PCD_YPLUS", "YMINUS": "PCD_YMINUS",
            "ZPLUS": "PCD_ZPLUS", "ZMINUS": "PCD_ZMINUS",
            "XAXIS": "PCD_XPLUS", "YAXIS": "PCD_YPLUS", "ZAXIS": "PCD_ZPLUS"}
FORM_TYPES = {"flatness": "DIMENSION_FLATNESS", "cylindricity": "DIMENSION_CYLINDRICITY",
              "circularity": "DIMENSION_ROUNDNESS", "perpendicularity": "DIMENSION_PERPENDICULARITY",
              "parallelism": "DIMENSION_PARALLELISM"}
TP_AXES = {"X": "DIMENSION_TRUE_X_LOCATION", "Y": "DIMENSION_TRUE_Y_LOCATION", "Z": "DIMENSION_TRUE_Z_LOCATION"}

MAX_CALLS_PER_BLOCK = 60


def _s(text) -> str:
    """Stringa BASIC tra virgolette (virgolette interne raddoppiate, niente a capo)."""
    return '"' + str(text).replace('"', '""').replace("\r", " ").replace("\n", " ") + '"'


def _n(x: float) -> str:
    return fmt(float(x), 4)


def _xyz(p) -> str:
    return ", ".join(_n(c) for c in p)


def _xyz_str(p) -> str:
    return ", ".join(_s(_n(c)) for c in p)


# --------------------------------------------------------------------------- helper BASIC

BASE_HELPERS = """Sub ScriviLog(Riga As String)
  On Error Resume Next
  Err.Clear
  If LogPath = "" Then Exit Sub
  Open LogPath For Append As #1
  Print #1, Riga
  Close #1
End Sub

Sub AnnotaErrore(Riga As String)
  NumErr = NumErr + 1
  If Len(Registro) < 1200 Then
    Registro = Registro & Riga & Chr(13) & Chr(10)
  End If
  Call ScriviLog("ERRORE [" & FaseCorrente & "]: " & Riga)
End Sub"""

HELPERS: dict[str, str] = {
    "nota": """Sub AnnotaNota(Riga As String)
  If Len(Registro) < 1200 Then
    Registro = Registro & Riga & Chr(13) & Chr(10)
  End If
  Call ScriviLog("NOTA [" & FaseCorrente & "]: " & Riga)
End Sub""",

    "comment": """Sub AggiungiCommento(Testo As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(SET_COMMENT, True)
  DmisCommand.CommentCommand.AddLine Testo
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("Commento: " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "move": """Sub AggiungiMuovi(Px As String, Py As String, Pz As String)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(MOVE_POINT, True)
  retval = DmisCommand.SetToggleString(1, NORM_RELEARN, 0)
  retval = DmisCommand.PutText(Px, THEO_X, 0)
  retval = DmisCommand.PutText(Py, THEO_Y, 0)
  retval = DmisCommand.PutText(Pz, THEO_Z, 0)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("MOVE/POINT: " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "mode": """Sub AggiungiModo(UsaDcc As Integer)
  Dim retval As Boolean
  Dim Trovato As Boolean
  Dim Campo As Long
  Dim Voce As Long
  Dim Testo As String
  Dim NomeModo As String
  Dim ErrDesc As String
  If UsaDcc <> 0 Then
    NomeModo = "DCC"
  Else
    NomeModo = "MANUAL"
  End If
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(MAN_DCC_MODE, True)
  If CampoModo = 0 Then
    For Campo = 1 To 3000
      Testo = ""
      Testo = UCase(DmisCommand.GetText(Campo, 0))
      If InStr(Testo, "DCC") > 0 Or InStr(Testo, "MANUAL") > 0 Then
        CampoModo = Campo
        Exit For
      End If
    Next Campo
  End If
  Trovato = False
  If CampoModo > 0 Then
    For Voce = 1 To 4
      retval = DmisCommand.SetToggleString(Voce, CampoModo, 0)
      Testo = UCase(DmisCommand.GetText(CampoModo, 0))
      If UsaDcc <> 0 Then
        If InStr(Testo, "DCC") > 0 And InStr(Testo, "MAN") = 0 Then
          Trovato = True
          Exit For
        End If
      Else
        If InStr(Testo, "MANUAL") > 0 And InStr(Testo, "DCC") = 0 Then
          Trovato = True
          Exit For
        End If
      End If
    Next Voce
  End If
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    If Not Trovato Then
      Call AnnotaErrore("MODE: impostare a mano MODE/" & NomeModo)
    End If
    Call AnnotaErrore("MODE/" & NomeModo & ": " & ErrDesc)
  Else
    If Not Trovato Then
      Call AnnotaErrore("MODE: impostare a mano MODE/" & NomeModo)
    End If
    NumOk = NumOk + 1
  End If
End Sub""",

    "tip": """Sub AggiungiPunta(TipNome As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(SET_ACTIVE_TIP, True)
  DmisCommand.ActiveTipCommand.TipID = TipNome
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("TIP " & TipNome & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "circle": """Sub AggiungiCerchio(Fid As String, Cx As Double, Cy As Double, Cz As Double, Vx As Double, Vy As Double, Vz As Double, Ax As Double, Ay As Double, Az As Double, Diam As Double, Inn As Integer, Np As Long, Prof As Double)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(AUTO_CIRCLE, True)
  Set DmisFeat = DmisCommand.FeatureCommand
  DmisFeat.ID = Fid
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_THEO, Cx, Cy, Cz)
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_TARG, Cx, Cy, Cz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_THEO, Vx, Vy, Vz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_TARG, Vx, Vy, Vz)
  retval = DmisFeat.PutVector(FVECTOR_ANGLE_VECTOR, FDATA_THEO, Ax, Ay, Az)
  DmisFeat.TheoDiam = Diam
  If Inn <> 0 Then
    DmisFeat.Inner = True
  Else
    DmisFeat.Inner = False
  End If
  DmisFeat.NumHits = Np
  DmisFeat.Depth = Prof
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "cylinder": """Sub AggiungiCilindro(Fid As String, Cx As Double, Cy As Double, Cz As Double, Vx As Double, Vy As Double, Vz As Double, Ax As Double, Ay As Double, Az As Double, Diam As Double, Inn As Integer, Np As Long, Prof As Double, Lung As Double)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(AUTO_CYLINDER, True)
  Set DmisFeat = DmisCommand.FeatureCommand
  DmisFeat.ID = Fid
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_THEO, Cx, Cy, Cz)
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_TARG, Cx, Cy, Cz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_THEO, Vx, Vy, Vz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_TARG, Vx, Vy, Vz)
  retval = DmisFeat.PutVector(FVECTOR_ANGLE_VECTOR, FDATA_THEO, Ax, Ay, Az)
  DmisFeat.TheoDiam = Diam
  If Inn <> 0 Then
    DmisFeat.Inner = True
  Else
    DmisFeat.Inner = False
  End If
  DmisFeat.NumHits = Np
  DmisFeat.Depth = Prof
  DmisFeat.TheoLength = Lung
  DmisFeat.NumRows = 2
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "plane": """Sub AggiungiPiano(Fid As String, Cx As Double, Cy As Double, Cz As Double, Nx As Double, Ny As Double, Nz As Double, Np As Long)
  Dim retval As Boolean
  Dim ErrDesc As String
  PianoHitErr = 0
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(AUTO_PLANE, True)
  Set DmisFeat = DmisCommand.FeatureCommand
  DmisFeat.ID = Fid
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_THEO, Cx, Cy, Cz)
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_TARG, Cx, Cy, Cz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_THEO, Nx, Ny, Nz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_TARG, Nx, Ny, Nz)
  DmisFeat.NumHits = Np
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "plane_hit": """Sub AggiungiPuntoPiano(Idx As Long, Hx As Double, Hy As Double, Hz As Double, Nx As Double, Ny As Double, Nz As Double)
  Dim retval As Boolean
  On Error Resume Next
  Err.Clear
  retval = DmisFeat.SetHit(Idx, FHITDATA_CENTROID, FDATA_THEO, Hx, Hy, Hz)
  retval = DmisFeat.SetHit(Idx, FHITDATA_VECTOR, FDATA_THEO, Nx, Ny, Nz)
  If Err.Number <> 0 Then
    PianoHitErr = 1
  End If
End Sub

Sub ChiudiPuntiPiano(Fid As String)
  If PianoHitErr <> 0 Then
    Call AnnotaNota(Fid & ": posizione dei punti non impostata, PC-DMIS usa la sua distribuzione")
  End If
End Sub""",

    "line": """Sub AggiungiLinea(Fid As String, X1 As Double, Y1 As Double, Z1 As Double, X2 As Double, Y2 As Double, Z2 As Double, Nx As Double, Ny As Double, Nz As Double)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(AUTO_LINE, True)
  Set DmisFeat = DmisCommand.FeatureCommand
  DmisFeat.ID = Fid
  retval = DmisFeat.PutPoint(FPOINT_STARTPOINT, FDATA_THEO, X1, Y1, Z1)
  retval = DmisFeat.PutPoint(FPOINT_ENDPOINT, FDATA_THEO, X2, Y2, Z2)
  retval = DmisFeat.PutVector(FVECTOR_SURFACE_VECTOR, FDATA_THEO, Nx, Ny, Nz)
  DmisFeat.NumHits = 2
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "point": """Sub AggiungiPunto(Fid As String, Px As Double, Py As Double, Pz As Double, Nx As Double, Ny As Double, Nz As Double)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(AUTO_VECTOR_FEATURE, True)
  Set DmisFeat = DmisCommand.FeatureCommand
  DmisFeat.ID = Fid
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_THEO, Px, Py, Pz)
  retval = DmisFeat.PutPoint(FPOINT_CENTROID, FDATA_TARG, Px, Py, Pz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_THEO, Nx, Ny, Nz)
  retval = DmisFeat.PutVector(FVECTOR_VECTOR, FDATA_TARG, Nx, Ny, Nz)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "constr_line": """Sub AggiungiLineaCostr(Fid As String, F1 As String, F2 As String)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(CONST_BF_LINE, True)
  retval = DmisCommand.PutText(Fid, ID, 0)
  retval = DmisCommand.PutText(F1, REF_ID, 1)
  retval = DmisCommand.PutText(F2, REF_ID, 2)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "align_start": """Sub AllineaInizio(Fid As String, Richiama As String)
  Dim retval As Boolean
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(START_ALIGN, True)
  retval = DmisCommand.PutText(Fid, ID, 0)
  DmisCommand.AlignmentCommand.InitID = Richiama
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("ALIGNMENT/START " & Fid & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "align_level": """Sub AllineaLivella(AsseNome As String, FeatNome As String)
  Dim retval As Boolean
  Dim Trovato As Boolean
  Dim Voce As Long
  Dim Testo As String
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(LEVEL_ALIGN, True)
  DmisCommand.AlignmentCommand.FeatID = FeatNome
  retval = DmisCommand.PutText(AsseNome, AXIS, 0)
  Testo = UCase(DmisCommand.GetText(AXIS, 0))
  Trovato = False
  If Testo = AsseNome Then Trovato = True
  If Not Trovato Then
    For Voce = 1 To 6
      retval = DmisCommand.SetToggleString(Voce, AXIS, 0)
      Testo = UCase(DmisCommand.GetText(AXIS, 0))
      If Testo = AsseNome Then
        Trovato = True
        Exit For
      End If
    Next Voce
  End If
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    If Not Trovato Then
      Call AnnotaErrore("LEVEL: impostare a mano l asse " & AsseNome)
    End If
    Call AnnotaErrore("ALIGNMENT/LEVEL " & AsseNome & ": " & ErrDesc)
  Else
    If Not Trovato Then
      Call AnnotaErrore("LEVEL: impostare a mano l asse " & AsseNome)
    End If
    NumOk = NumOk + 1
  End If
End Sub""",

    "align_rotate": """Sub AllineaRuota(AsseCod As Long, AttornoCod As Long, FeatNome As String, Descr As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(ROTATE_ALIGN, True)
  DmisCommand.AlignmentCommand.AXIS = AsseCod
  DmisCommand.AlignmentCommand.AboutAxis = AttornoCod
  DmisCommand.AlignmentCommand.FeatID = FeatNome
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("ALIGNMENT/ROTATE " & Descr & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "align_trans": """Sub AllineaTrasla(AsseCod As Long, FeatNome As String, Descr As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(TRANS_ALIGN, True)
  DmisCommand.AlignmentCommand.AXIS = AsseCod
  DmisCommand.AlignmentCommand.FeatID = FeatNome
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("ALIGNMENT/TRANS " & Descr & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "align_end": """Sub AllineaFine
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(END_ALIGN, True)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("ALIGNMENT/END: " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "dim_val": """Sub DimValori(TipoCod As Long, Nom As Double, Piu As Double, Meno As Double, Descr As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(TipoCod, True)
  DmisCommand.DimensionCommand.NOMINAL = Nom
  DmisCommand.DimensionCommand.Plus = Piu
  DmisCommand.DimensionCommand.Minus = Meno
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Descr & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "dim_diam": """Sub DimDiametro(Did As String, FeatNome As String, Nom As Double, Piu As Double, Meno As Double)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(DIMENSION_START_LOCATION, True)
  DmisCommand.DimensionCommand.ID = Did
  DmisCommand.DimensionCommand.Feat1 = FeatNome
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " diametro " & FeatNome & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
  Call DimValori(DIMENSION_D_LOCATION, Nom, Piu, Meno, Did & " riga D")
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(DIMENSION_END_LOCATION, True)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " fine: " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "dim_pos": """Sub DimPosizione(Did As String, Ft As String, D1 As String, D2 As String, D3 As String, A1 As Long, N1 As String, V1 As Double, A2 As Long, N2 As String, V2 As Double, Dm As Double, Tl As Double)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(DIMENSION_TRUE_START_POSITION, True)
  DmisCommand.DimensionCommand.ID = Did
  DmisCommand.DimensionCommand.Feat1 = Ft
  If D1 <> "" Then DmisCommand.DimensionCommand.Datum1 = D1
  If D2 <> "" Then DmisCommand.DimensionCommand.DATUM2 = D2
  If D3 <> "" Then DmisCommand.DimensionCommand.Datum3 = D3
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " posizione " & Ft & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
  If N1 <> "" Then
    Call DimValori(A1, V1, 0.0000, 0.0000, Did & " asse " & N1)
  End If
  If N2 <> "" Then
    Call DimValori(A2, V2, 0.0000, 0.0000, Did & " asse " & N2)
  End If
  Call DimValori(DIMENSION_TRUE_DF_LOCATION, Dm, 0.0000, 0.0000, Did & " DF")
  Call DimValori(DIMENSION_TRUE_DIAM_LOCATION, 0.0000, Tl, 0.0000, Did & " TP")
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(DIMENSION_TRUE_END_POSITION, True)
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " fine: " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "dim_dist": """Sub DimDistanza(Did As String, FeatNome As String, RefNome As String, Nom As Double, Piu As Double, Meno As Double)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(DIMENSION_3D_DISTANCE, True)
  DmisCommand.DimensionCommand.ID = Did
  DmisCommand.DimensionCommand.Feat1 = FeatNome
  DmisCommand.DimensionCommand.Feat2 = RefNome
  DmisCommand.DimensionCommand.NOMINAL = Nom
  DmisCommand.DimensionCommand.Plus = Piu
  DmisCommand.DimensionCommand.Minus = Meno
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " distanza " & FeatNome & " " & RefNome & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",

    "dim_form": """Sub DimForma(TipoCod As Long, Did As String, FeatNome As String, RefNome As String, TolVal As Double, TipoNome As String)
  Dim ErrDesc As String
  On Error Resume Next
  Err.Clear
  Set DmisCommand = DmisCommands.Add(TipoCod, True)
  DmisCommand.DimensionCommand.ID = Did
  If RefNome <> "" Then
    DmisCommand.DimensionCommand.Feat1 = RefNome
    DmisCommand.DimensionCommand.Feat2 = FeatNome
  Else
    DmisCommand.DimensionCommand.Feat1 = FeatNome
  End If
  DmisCommand.DimensionCommand.NOMINAL = 0.0000
  DmisCommand.DimensionCommand.Plus = TolVal
  DmisCommand.DimensionCommand.Minus = 0.0000
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore(Did & " " & TipoNome & ": " & ErrDesc)
  Else
    NumOk = NumOk + 1
  End If
End Sub""",
}

HEADER = """' =====================================================================================
'  Alinea - script PC-DMIS che crea il programma {part}.PRG
'
'  COME SI USA:
'   1. In PC-DMIS (meglio offline e senza altri programmi pesanti aperti) apri l'editor
'      degli script BASIC (Strumenti > Editor script BASIC). Non inserirlo dentro una
'      routine in esecuzione.
'   2. File > Apri questo file .bas, poi Esegui (F5).
'   3. Rispondi alle domande (percorso del .PRG, tastatore, online/offline): lo script crea
'      feature, allineamenti e dimensioni, salva il programma e mostra un rapporto finale.
'      L'avanzamento e gli eventuali errori sono salvati progressivamente in .alinea.log.
'   4. Prima dell'esecuzione in DCC verifica il programma con la simulazione di PC-DMIS.
' =====================================================================================

Dim DmisApp As Object
Dim DmisPart As Object
Dim DmisCommands As Object
Dim DmisCommand As Object
Dim DmisFeat As Object
Dim NumOk As Long
Dim NumErr As Long
Dim CampoModo As Long
Dim PianoHitErr As Integer
Dim LogPath As String
Dim Registro As String
Dim FaseCorrente As String
"""

MAIN_HEAD = """Sub Main
  Dim Percorso As String
  Dim Tastatore As String
  Dim Macchina As String
  Dim Messaggio As String
  Dim ErrDesc As String
  Dim Risposta As Integer

  NumOk = 0
  NumErr = 0
  CampoModo = 0
  PianoHitErr = 0
  LogPath = ""
  Registro = ""
  FaseCorrente = "Avvio"
  Set DmisApp = CreateObject("PCDLRN.Application")
  Percorso = InputBox("Percorso completo del programma da creare (la cartella deve esistere):", "Alinea - {part}", CurDir & "\\{part}.PRG")
  If Percorso = "" Then Exit Sub
  Tastatore = InputBox("Nome del file tastatore (.PRB) da caricare:", "Alinea - {part}", {probe})
  If Tastatore = "" Then Exit Sub
  Risposta = MsgBox("PC-DMIS e' collegato alla macchina (online)?" & Chr(13) & "Si = CMM1     No = Offline", 36, "Alinea - {part}")
  If Risposta = 6 Then
    Macchina = "CMM1"
  Else
    Macchina = "Offline"
  End If

  On Error Resume Next
  Err.Clear
  Set DmisPart = DmisApp.PartPrograms.Add(Percorso, MM, Macchina, Tastatore)
  If Err.Number <> 0 Then
    MsgBox "Non riesco a creare il programma " & Percorso & Chr(13) & Err.Description & Chr(13) & "Controlla che la cartella esista e che il tastatore " & Tastatore & " sia definito.", 16, "Alinea"
    Exit Sub
  End If
  Set DmisCommands = DmisPart.Commands
  LogPath = Percorso & ".alinea.log"
  Err.Clear
  Open LogPath For Output As #1
  Print #1, "Alinea - creazione di " & Percorso
  Print #1, "Tastatore: " & Tastatore & "   Modo: " & Macchina & "   Blocchi: {nblocks}"
  Close #1
  Err.Clear
"""

MAIN_TAIL = """
  ' ---------------------------------------------------------------- salvataggio e rapporto
  FaseCorrente = "Salvataggio"
  Call ScriviLog("Avvio Salvataggio (ok=" & NumOk & ", err=" & NumErr & ")")
  On Error Resume Next
  Err.Clear
  DmisPart.RefreshPart
  Err.Clear
  DmisPart.Save
  If Err.Number <> 0 Then
    Err.Clear
    DmisPart.SaveAs Percorso
  End If
  If Err.Number <> 0 Then
    ErrDesc = Err.Description
    Call AnnotaErrore("Salvataggio: " & ErrDesc)
  End If
  Call ScriviLog("Comandi creati: " & NumOk & "   Problemi: " & NumErr)
  Messaggio = "Programma creato: " & Percorso & Chr(13) & "Comandi creati: " & NumOk & Chr(13)
  If NumErr = 0 Then
    Messaggio = Messaggio & "Nessun problema." & Chr(13) & "Verificare il programma con la simulazione prima del DCC."
  Else
    Messaggio = Messaggio & "Problemi: " & NumErr & " (dettagli nel file " & Percorso & ".alinea.log)" & Chr(13) & Chr(13) & Left(Registro, 900)
  End If
  MsgBox Messaggio, 64, "Alinea - {part}"
End Sub
"""


# --------------------------------------------------------------------------- raccolta chiamate

class _Collector:
    def __init__(self) -> None:
        self.used: set[str] = set()
        self.groups: list[list[str]] = []

    def need(self, *names: str) -> None:
        self.used.update(names)

    def emit(self, *calls: str) -> None:
        if calls:
            self.groups.append(list(calls))


def _comment(c: _Collector, text: str) -> str:
    c.need("comment")
    return f"Call AggiungiCommento({_s(text)})"


def _move(c: _Collector, p) -> str:
    c.need("move")
    return f"Call AggiungiMuovi({_xyz_str(p)})"


def _mode(c: _Collector, dcc: bool) -> None:
    c.need("mode")
    c.emit(f"Call AggiungiModo({1 if dcc else 0})")


def _tip(c: _Collector, tip: str) -> None:
    c.need("tip")
    c.emit(f"Call AggiungiPunta({_s(tip)})")


def _circle(c: _Collector, o: dict) -> list[str]:
    inner = 1 if o["inner"] else 0
    if o["cylinder"]:
        c.need("cylinder")
        return [(f"Call AggiungiCilindro({_s(o['id'])}, {_xyz(o['center'])}, {_xyz(o['vector'])}, "
                 f"{_xyz(o['angle_vec'])}, {_n(o['diam'])}, {inner}, {int(o['hits'])}, "
                 f"{_n(o['depth'])}, {_n(o['length'])})")]
    c.need("circle")
    return [(f"Call AggiungiCerchio({_s(o['id'])}, {_xyz(o['center'])}, {_xyz(o['vector'])}, "
             f"{_xyz(o['angle_vec'])}, {_n(o['diam'])}, {inner}, {int(o['hits'])}, {_n(o['depth'])})")]


def _plane(c: _Collector, o: dict) -> list[str]:
    c.need("plane")
    calls = [f"Call AggiungiPiano({_s(o['id'])}, {_xyz(o['centroid'])}, {_xyz(o['normal'])}, {len(o['hits'])})"]
    if o["hits"]:
        c.need("nota", "plane_hit")
        for n, h in enumerate(o["hits"], 1):
            calls.append(f"Call AggiungiPuntoPiano({n}, {_xyz(h)}, {_xyz(o['normal'])})")
        calls.append(f"Call ChiudiPuntiPiano({_s(o['id'])})")
    return calls


def _line(c: _Collector, o: dict) -> list[str]:
    c.need("line")
    return [f"Call AggiungiLinea({_s(o['id'])}, {_xyz(o['start'])}, {_xyz(o['end'])}, {_xyz(o['normal'])})"]


def _point(c: _Collector, o: dict) -> list[str]:
    c.need("point")
    return [f"Call AggiungiPunto({_s(o['id'])}, {_xyz(o['p'])}, {_xyz(o['normal'])})"]


def _constr_line(c: _Collector, o: dict) -> None:
    c.need("constr_line")
    c.emit(f"Call AggiungiLineaCostr({_s(o['id'])}, {_s(o['feats'][0])}, {_s(o['feats'][1])})")


def _align(c: _Collector, o: dict) -> None:
    k = o["kind"]
    if k == "LEVEL":
        c.need("align_level")
        c.emit(f"Call AllineaLivella({_s(o['axis'])}, {_s(o['feat'])})")
    elif k == "ROTATE":
        c.need("align_rotate")
        descr = f"{o['axis']} {o['feat']}"
        c.emit(f"Call AllineaRuota({AXIS_PCD[o['axis']]}, {AXIS_PCD[o['about']]}, {_s(o['feat'])}, {_s(descr)})")
    else:
        c.need("align_trans")
        descr = f"{o['axis']} {o['feat']}"
        c.emit(f"Call AllineaTrasla({AXIS_PCD[o['axis']]}, {_s(o['feat'])}, {_s(descr)})")


def _dim(c: _Collector, o: dict) -> None:
    kind, did = o["kind"], o["id"]
    calls = [_comment(c, o["label"])]
    if kind == "diameter":
        c.need("dim_val", "dim_diam")
        calls.append(f"Call DimDiametro({_s(did)}, {_s(o['feat'])}, {_n(o['nominal'])}, {_n(o['plus'])}, {_n(o['minus'])})")
    elif kind == "position":
        c.need("dim_val", "dim_pos")
        dats = (list(o.get("datums") or []) + ["", "", ""])[:3]
        axes = list(o["axes"].items())[:2]
        a1_cod, a1_nm, a1_val = (TP_AXES[axes[0][0]], axes[0][0], _n(axes[0][1])) if len(axes) >= 1 else ("0", "", "0.0000")
        a2_cod, a2_nm, a2_val = (TP_AXES[axes[1][0]], axes[1][0], _n(axes[1][1])) if len(axes) >= 2 else ("0", "", "0.0000")
        calls.append(
            f"Call DimPosizione({_s(did)}, {_s(o['feat'])}, {_s(dats[0])}, {_s(dats[1])}, {_s(dats[2])}, "
            f"{a1_cod}, {_s(a1_nm)}, {a1_val}, {a2_cod}, {_s(a2_nm)}, {a2_val}, {_n(o['diam'])}, {_n(o['tol'])})"
        )
        if o.get("modifier") in ("MMC", "LMC"):
            calls.append(_comment(c, f"Impostare il modificatore {o['modifier']} sulla dimensione {did}"))
    elif kind == "distance":
        c.need("dim_dist")
        calls.append(
            f"Call DimDistanza({_s(did)}, {_s(o['feat'])}, {_s(o['ref'])}, "
            f"{_n(o['nominal'])}, {_n(o['plus'])}, {_n(o['minus'])})"
        )
    elif kind in FORM_TYPES:
        c.need("dim_form")
        ref = o.get("ref") or ""
        calls.append(f"Call DimForma({FORM_TYPES[kind]}, {_s(did)}, {_s(o['feat'])}, {_s(ref)}, {_n(o['tol'])}, {_s(kind)})")
    else:
        calls.append(_comment(c, f"{did}: controllo {kind} da inserire a mano"))
    c.emit(*calls)


def _chunk_groups(groups: list[list[str]], max_calls: int) -> list[list[str]]:
    """Raggruppa le chiamate in blocchi di dimensione limitata senza spezzare gruppi atomici."""
    blocks: list[list[str]] = []
    cur: list[str] = []
    for grp in groups:
        if cur and len(cur) + len(grp) > max_calls:
            blocks.append(cur)
            cur = []
        cur.extend(grp)
    if cur:
        blocks.append(cur)
    return blocks


def build_basic(ops: list[dict], part_name: str, probe: str) -> str:
    """Script BASIC che ricrea in PC-DMIS il programma descritto da `ops` (vedi pcdmis.generate)."""
    part = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in part_name) or "PEZZO"
    c = _Collector()
    pending_return: list | None = None

    def feature(fn, o, pre_moves: list[str] | None = None) -> None:
        nonlocal pending_return
        calls = list(pre_moves or [])
        calls.extend(fn(c, o))
        if pending_return:
            for p in pending_return:
                calls.append(_move(c, p))
            pending_return = None
        c.emit(*calls)

    for o in ops:
        k = o["op"]
        if k == "comment":
            c.emit(*(_comment(c, ln) for ln in o["lines"]))
        elif k == "mode":
            _mode(c, o["mode"] == "DCC")
        elif k == "tip":
            _tip(c, o["tip"])
        elif k == "safe_path":
            c.emit(*(_move(c, p) for p in o["points"]))
            pending_return = list(reversed(o["points"]))
        elif k == "circle":
            feature(_circle, o)
        elif k == "plane":
            pre: list[str] = []
            if pending_return and o["hits"] and abs(o["normal"][2]) > 0.9:
                # piano orizzontale: scende sopra il primo punto di tastatura, non sopra il centro
                zc = pending_return[-1][2]
                h1 = o["hits"][0]
                pre.append(_move(c, [h1[0], h1[1], zc]))
                pending_return = [[h1[0], h1[1], zc]] + pending_return
            feature(_plane, o, pre)
        elif k == "line":
            feature(_line, o)
        elif k == "point":
            feature(_point, o)
        elif k == "constr_line":
            _constr_line(c, o)
        elif k == "align_start":
            c.need("align_start")
            c.emit(f"Call AllineaInizio({_s(o['id'])}, {_s(o['recall'])})")
        elif k == "align":
            _align(c, o)
        elif k == "align_end":
            c.need("align_end")
            c.emit("Call AllineaFine")
        elif k == "dim":
            _dim(c, o)
        # move_point/move_clearplane/clearp del testo: nello script il percorso sicuro è esplicito

    blocks = _chunk_groups(c.groups, MAX_CALLS_PER_BLOCK)
    nblocks = len(blocks)

    sections: list[str] = [HEADER.replace("{part}", part).rstrip("\n"), BASE_HELPERS]
    for name, code in HELPERS.items():
        if name in c.used:
            sections.append(code)

    for idx, blk in enumerate(blocks, 1):
        sub_lines = [
            f"Sub Blocco{idx}",
            f'  FaseCorrente = "Blocco {idx}/{nblocks}"',
            '  Call ScriviLog("Avvio " & FaseCorrente & " (ok=" & NumOk & ", err=" & NumErr & ")")',
        ]
        sub_lines.extend("  " + ln for ln in blk)
        sub_lines.append("End Sub")
        sections.append("\n".join(sub_lines))

    main_calls = "\n".join(f"  Call Blocco{idx}" for idx in range(1, nblocks + 1))
    main = (MAIN_HEAD.replace("{part}", part).replace("{probe}", _s(probe)).replace("{nblocks}", str(nblocks))
            + main_calls
            + MAIN_TAIL.replace("{part}", part))
    sections.append(main.rstrip("\n"))

    text = "\n\n".join(sections) + "\n"
    # PC-DMIS BASIC (Cypress Enable) vuole CRLF
    return "\r\n".join(text.split("\n"))

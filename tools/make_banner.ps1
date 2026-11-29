# Regenerate the README banner and the GitHub social-preview image.
#
#     powershell -ExecutionPolicy Bypass -File tools\make_banner.ps1
#
# Writes docs\banner.png (1680x448: twice the width GitHub shows a README
# image at, so it stays sharp on high-DPI displays) and
# docs\social-preview.png (1280x640, uploaded by hand under the repository's
# Settings > Social preview). Drawn with GDI+ in the app's own palette and
# typeface so the page matches the window.
#
# Keep this file pure ASCII: Windows PowerShell 5.1 reads a BOM-less script as
# ANSI, so special characters are built from their code points instead.
# PowerShell variables are case-insensitive ($w IS $W) - mind the names.

param(
    [string]$OutDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'docs')
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

# -- palette (ui_kit.py) ------------------------------------------------------
$BG = '#020104'; $RED = '#EE0000'; $RED_BRIGHT = '#FF2222'; $RED_GLOW = '#FF5555'
$AMBER = '#FF9900'; $GREEN = '#00FF44'; $BLUE = '#0099FF'; $BLUE_BRIGHT = '#44BBFF'
$TEXT = '#F0E8FF'

$ARROW = [string][char]0x2192
$DOT   = [string][char]0x00B7

function Hex([string]$h, [int]$a = 255) {
    $c = [System.Drawing.ColorTranslator]::FromHtml($h)
    [System.Drawing.Color]::FromArgb($a, $c.R, $c.G, $c.B)
}

function Courier([single]$px) {
    New-Object System.Drawing.Font 'Courier New', $px, ([System.Drawing.FontStyle]::Bold), ([System.Drawing.GraphicsUnit]::Pixel)
}

function Solid([string]$h, [int]$a = 255) {
    New-Object System.Drawing.SolidBrush (Hex $h $a)
}

# $Zoom scales every measurement; $Top is where the title starts (before zoom).
function Draw-Banner {
    param([int]$Wide, [int]$High, [string]$Path, [single]$Top, [single]$Zoom = 1.0,
          [string]$Tagline = '')

    $Z = $Zoom
    $bmp = New-Object System.Drawing.Bitmap $Wide, $High, ([System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
    $g.Clear((Hex $BG))

    $fmt = [System.Drawing.StringFormat]::GenericTypographic.Clone()
    $fmt.FormatFlags = $fmt.FormatFlags -bor [System.Drawing.StringFormatFlags]::MeasureTrailingSpaces
    $origin = New-Object System.Drawing.PointF 0, 0

    # -- a low red glow behind the title --------------------------------------
    $glow = New-Object System.Drawing.Drawing2D.GraphicsPath
    $glow.AddEllipse([single](-0.10 * $Wide), [single]($Top * $Z - 0.75 * $High),
                     [single](1.20 * $Wide), [single](1.9 * $High))
    $pgb = New-Object System.Drawing.Drawing2D.PathGradientBrush $glow
    $pgb.CenterColor = Hex $RED 52
    $pgb.SurroundColors = [System.Drawing.Color[]]@((Hex $RED 0))
    $g.FillPath($pgb, $glow)

    # -- the waterfall: thin falling streaks, brighter at the head ------------
    $rnd = New-Object System.Random 7
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::None
    $col = [int](10 * $Z); $thick = [Math]::Max(2, [int][Math]::Round(2 * $Z))
    $count = [int](0.085 * ($Wide / $Z) * ($High / $Z) / 340)
    for ($i = 0; $i -lt $count; $i++) {
        $x   = $rnd.Next(0, [int]($Wide / $col)) * $col + [int](4 * $Z)
        $len = [int]($rnd.Next(36, 200) * $Z)
        $y   = $rnd.Next([int](-80 * $Z), $High)
        $a   = $rnd.Next(22, 78)
        $brushRect = New-Object System.Drawing.RectangleF $x, ($y - 1), $thick, ($len + 2)
        $lg = New-Object System.Drawing.Drawing2D.LinearGradientBrush $brushRect, (Hex $RED 0), (Hex $RED $a), 90.0
        $g.FillRectangle($lg, $x, $y, $thick, $len)
        $head = Solid $RED_GLOW ([Math]::Min(255, $a * 2 + 20))
        $cap = [Math]::Max(3, [int](3 * $Z))
        $g.FillRectangle($head, $x, ($y + $len - $cap), $thick, $cap)
        $lg.Dispose(); $head.Dispose()
    }
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias

    # -- title with chromatic aberration (same recipe as the window) ----------
    $title = 'DX12  UPGRADE  TOOL'
    $tf = Courier (92 * $Z)
    $ts = $g.MeasureString($title, $tf, $origin, $fmt)
    $tx = [single](($Wide - $ts.Width) / 2)
    $ty = [single]($Top * $Z)
    $off = [single](4 * $Z)
    $g.DrawString($title, $tf, (Solid $BLUE 105), ($tx - $off), $ty, $fmt)
    $g.DrawString($title, $tf, (Solid '#8A0000' 235), ($tx + $off), [single]($ty + 2 * $Z), $fmt)
    $g.DrawString($title, $tf, (Solid $RED_BRIGHT), $tx, $ty, $fmt)

    # -- glitch: displace two thin horizontal slices of the title -------------
    $snap = $bmp.Clone((New-Object System.Drawing.Rectangle 0, 0, $Wide, $High), $bmp.PixelFormat)
    $g.CompositingMode   = [System.Drawing.Drawing2D.CompositingMode]::SourceCopy
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
    $g.PixelOffsetMode   = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
    $sx = [int]($tx - 60 * $Z); $sWide = [int]($ts.Width + 120 * $Z)
    foreach ($s in @(@(0.33, 0.040, 13), @(0.66, 0.055, -9))) {
        $y0 = [int]($ty + $s[0] * $ts.Height); $h0 = [Math]::Max(3, [int]($s[1] * $ts.Height))
        $src = New-Object System.Drawing.Rectangle $sx, $y0, $sWide, $h0
        $dst = New-Object System.Drawing.Rectangle ($sx + [int]($s[2] * $Z)), $y0, $sWide, $h0
        $g.DrawImage($snap, $dst, $src, [System.Drawing.GraphicsUnit]::Pixel)
    }
    $snap.Dispose()
    $g.CompositingMode = [System.Drawing.Drawing2D.CompositingMode]::SourceOver
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Default

    # -- brand line ------------------------------------------------------------
    $brand = 'V E R S A C E   W A T E R F A L L'
    $bf = Courier (17 * $Z)
    $bs = $g.MeasureString($brand, $bf, $origin, $fmt)
    $by = [single]($ty + $ts.Height + 10 * $Z)
    $g.DrawString($brand, $bf, (Solid $RED), [single](($Wide - $bs.Width) / 2), $by, $fmt)
    $y = $by + $bs.Height

    # -- optional tagline (social preview only; the README has it as text) ----
    if ($Tagline) {
        $gf = Courier (25 * $Z)
        $gs = $g.MeasureString($Tagline, $gf, $origin, $fmt)
        $y += 34 * $Z
        $g.DrawString($Tagline, $gf, (Solid $TEXT), [single](($Wide - $gs.Width) / 2), [single]$y, $fmt)
        $y += $gs.Height
    }

    # -- status chips, as on the cards ----------------------------------------
    $chips = @(
        @('REPAIR NEEDED',         $RED_BRIGHT,  '#2A0000'),
        @("UPDATE $ARROW 1.618.5", $AMBER,       '#2A1700'),
        @('UP TO DATE',            $GREEN,       '#00240A'),
        @("WINDOWS DX12 $DOT 616", $BLUE_BRIGHT, '#001833')
    )
    $cf = Courier (16 * $Z)
    $padL = 16 * $Z; $padR = 14 * $Z; $gap = 14 * $Z; $chipHigh = 32 * $Z; $bar = 4 * $Z
    $widths = @(); $total = 0
    foreach ($c in $chips) {
        $chipWide = $g.MeasureString($c[0], $cf, $origin, $fmt).Width + $padL + $padR
        $widths += $chipWide; $total += $chipWide
    }
    $total += $gap * ($chips.Count - 1)
    $cx = ($Wide - $total) / 2
    $cy = $y + 30 * $Z
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::None
    for ($i = 0; $i -lt $chips.Count; $i++) {
        $c = $chips[$i]; $chipWide = $widths[$i]
        $g.FillRectangle((Solid $c[2]), [single]$cx, [single]$cy, [single]$chipWide, [single]$chipHigh)
        $g.FillRectangle((Solid $c[1]), [single]$cx, [single]$cy, [single]$bar, [single]$chipHigh)
        $th = $g.MeasureString($c[0], $cf, $origin, $fmt).Height
        $g.DrawString($c[0], $cf, (Solid $c[1]), [single]($cx + $padL), [single]($cy + ($chipHigh - $th) / 2), $fmt)
        $cx += $chipWide + $gap
    }

    # -- edges fall off to black ----------------------------------------------
    $vWide = [int](0.17 * $Wide)
    $lr = New-Object System.Drawing.Rectangle -1, 0, ($vWide + 2), $High
    $lb = New-Object System.Drawing.Drawing2D.LinearGradientBrush $lr, (Hex $BG 235), (Hex $BG 0), 0.0
    $g.FillRectangle($lb, 0, 0, $vWide, $High)
    $rr = New-Object System.Drawing.Rectangle ($Wide - $vWide - 1), 0, ($vWide + 2), $High
    $rb = New-Object System.Drawing.Drawing2D.LinearGradientBrush $rr, (Hex $BG 0), (Hex $BG 235), 0.0
    $g.FillRectangle($rb, ($Wide - $vWide), 0, $vWide, $High)

    # -- CRT scanlines: one dark row in four (in three at 1x) -----------------
    $period = [Math]::Max(3, [int][Math]::Round(3 * $Z))
    $scan = New-Object System.Drawing.Pen (Hex '#000000' 62), 1
    for ($sy = 0; $sy -lt $High; $sy += $period) { $g.DrawLine($scan, 0, $sy, $Wide, $sy) }

    # -- frame lines and the scan beam, as in the window ----------------------
    $edge = [Math]::Max(3, [int][Math]::Round(3 * $Z))
    $g.FillRectangle((Solid $RED), 0, 0, $Wide, $edge)
    $g.FillRectangle((Solid $RED), 0, ($High - $edge), $Wide, $edge)
    $beamWide = [int](240 * $Z); $beamX = [int](0.60 * $Wide)
    $beamRect = New-Object System.Drawing.Rectangle ($beamX - 1), ($High - $edge), ($beamWide + 2), $edge
    $beam = New-Object System.Drawing.Drawing2D.LinearGradientBrush $beamRect, (Hex $RED), (Hex $RED), 0.0
    $blend = New-Object System.Drawing.Drawing2D.ColorBlend 3
    $blend.Colors = [System.Drawing.Color[]]@((Hex $RED), (Hex '#FF9A9A'), (Hex $RED))
    $blend.Positions = [single[]]@(0.0, 0.5, 1.0)
    $beam.InterpolationColors = $blend
    $g.FillRectangle($beam, $beamX, ($High - $edge), $beamWide, $edge)

    $g.Dispose()
    $bmp.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    '{0}  {1}x{2}  {3} KB' -f (Split-Path -Leaf $Path), $Wide, $High, [int]((Get-Item $Path).Length / 1KB)
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Draw-Banner -Wide 1680 -High 448 -Top 62 -Zoom 1.3125 -Path (Join-Path $OutDir 'banner.png')
Draw-Banner -Wide 1280 -High 640 -Top 140 -Zoom 1.08 -Path (Join-Path $OutDir 'social-preview.png') `
    -Tagline 'See which DirectX 12 runtime every game really loads.'

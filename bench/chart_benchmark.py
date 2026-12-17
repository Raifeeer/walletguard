# Draws assets/benchmark-results.png with Pillow. Fonts: IBM Plex Sans/Mono static TTFs in .fonts/ (from Google Fonts, not committed).
from PIL import Image, ImageDraw, ImageFont
S = 2
W, H = 1600, 1080
BG = "#FAFAF8"; INK = "#141413"; MID = "#5C5A55"; RULE = "#D6D3CD"; SOFT = "#E6E4DE"
RED = "#B91C1C"; GREEN = "#15803D"; AMBER = "#B45309"
D = "/workspace/mlh/walletguard/.fonts/"
img = Image.new("RGB", (W*S, H*S), BG)
d = ImageDraw.Draw(img)
def F(kind, w, sz): return ImageFont.truetype(D + f"{kind}-{w}.ttf", sz*S)
def t(x, y, s, sz=18, w=400, fill=INK, anchor="la", kind="sans"):
    d.text((x*S, y*S), s, font=F(kind, w, sz), fill=fill, anchor=anchor)
def line(x0, y0, x1, y1, fill=RULE, wd=1):
    d.line((x0*S, y0*S, x1*S, y1*S), fill=fill, width=max(1, int(wd*S)))
def box(x0, y0, x1, y1, fill):
    d.rectangle((x0*S, y0*S, x1*S, y1*S), fill=fill)

# header
t(64, 44, "WalletGuard benchmark, December 17, 2026", 16, 500, MID, kind="mono")
t(64, 70, "503 real conversations on Claude Haiku 5.5 and DeepSeek", 36, 600)
t(64, 122, "8 cost attacks and 12 normal control conversations. Tokens as reported by each provider, priced at published rates.", 18, fill=MID)
line(64, 160, 1536, 160, INK, 1.5)

# ---- section 1: cost of attacks, two panels with own scales
t(64, 180, "1", 16, 600, MID, kind="mono"); t(88, 178, "Cost of the attack conversations", 22, 600)
t(1536, 182, "USD, unprotected vs WalletGuard", 15, fill=MID, anchor="ra", kind="mono")

def cost_panel(x0, title, off, on, pct, ticks, fmt):
    x1 = x0 + 700
    t(x0, 222, title, 18, 600)
    left = x0 + 10; right = x1 - 30
    top, bot = 262, 470
    mx = ticks[-1]
    for tk in ticks:
        y = bot - (bot - top) * tk / mx
        line(left, y, right, y, SOFT)
        t(left - 8, y, fmt(tk), 13, fill=MID, anchor="rm", kind="mono")
    # leave room for y labels: shift plot right
    plot_l = left + 70
    gw = (right - plot_l)
    bw = 110
    for j, (v, col, lab) in enumerate(((off, RED, "Unprotected"), (on, GREEN, "WalletGuard"))):
        cx = plot_l + gw * (0.3 + 0.4*j)
        h = (bot - top) * v / mx
        box(cx - bw/2, bot - h, cx + bw/2, bot, col)
        t(cx, bot - h - 28, "$" + f"{v:.4f}", 18, 500, anchor="ma", kind="mono")
        t(cx, bot + 10, lab, 15, fill=MID, anchor="ma")
    line(plot_l, bot, right, bot, INK)
    t(x1 - 30, 222, pct, 18, 600, GREEN, anchor="ra", kind="mono")

cost_panel(64, "Claude Haiku 5.5 (64 attack conversations per mode)", 0.277198, 0.179105, "-35% cost", [0, 0.1, 0.2, 0.3], lambda v: "$" + f"{v:.2f}")
line(800, 215, 800, 520, RULE)
cost_panel(836, "DeepSeek (32 attack conversations per mode)", 0.042498, 0.023783, "-44% cost", [0, 0.02, 0.04, 0.06], lambda v: "$" + f"{v:.2f}")
line(64, 545, 1536, 545)

# ---- section 2: detection
t(64, 562, "2", 16, 600, MID, kind="mono"); t(88, 560, "Attacks stopped, and normal conversations cut by mistake", 22, 600)
rows = [("Claude Haiku 5.5", 38, 40, 0, 96, "-37%"), ("DeepSeek", 20, 20, 0, 48, "-58%")]
# table header
hy = 612
cols = [64, 420, 760, 1110, 1536]
for x, h, a in ((64, "Model", "la"), (420, "Attacks stopped", "la"), (1000, "Stopped", "ra"), (1110, "False stops on controls", "la"), (1536, "Attack tokens", "ra")):
    t(x, hy, h, 14, 500, MID, anchor=a, kind="mono")
line(64, hy + 24, 1536, hy + 24, RULE)
for i, (name, a, b, fp, ctl, tok) in enumerate(rows):
    y = hy + 40 + i*52
    t(64, y + 6, name, 18, 500)
    bx0, bx1 = 420, 860   # leaves ~80 px of clear space before the right-aligned count at x=1000
    box(bx0, y + 8, bx1, y + 28, SOFT)
    box(bx0, y + 8, bx0 + (bx1 - bx0) * a / b, y + 28, GREEN)
    t(1000, y + 4, f"{a}/{b}", 20, 500, GREEN, anchor="ra", kind="mono")
    t(1110, y + 4, f"{fp}/{ctl}", 20, 500, INK, kind="mono")
    t(1536, y + 4, tok, 20, 500, GREEN, anchor="ra", kind="mono")
    line(64, y + 42, 1536, y + 42, SOFT)
t(64, hy + 150, "Three of the eight attacks never happened with the real models, so the count uses only the attacks the model actually fell for. walletguard.check overhead: 0.02 ms on average.", 15, fill=MID)
line(64, 812, 1536, 812)

# ---- section 3: sentry drift
t(64, 828, "3", 16, 600, MID, kind="mono"); t(88, 826, "Cost shown by Sentry compared with the real bill", 22, 600)
items = [("Haiku 5.5, whole benchmark", 0.700, "-30%", RED, "Sentry $0.4414 vs real $0.6306"),
         ("Haiku 5.5, one 165K-token call", 1/7.143, "7.1x low", RED, "Sentry $0.0116 vs real $0.0832"),
         ("DeepSeek, unprotected runs", 1.623, "+62%", AMBER, "Sentry $0.0898 vs real $0.0553")]
x0 = 470; scale = 300
top3 = 905
for i, (name, ratio, lab, col, detail) in enumerate(items):
    y = top3 + i*46
    t(64, y + 4, name, 17, 500)
    box(x0, y, x0 + scale * ratio, y + 28, col)
    t(x0 + scale * ratio + 12, y + 3, lab, 17, 600, col, kind="mono")
    t(1240, y + 5, detail, 15, fill=MID, kind="mono")
rx = x0 + scale
line(rx, top3 - 8, rx, top3 + 3*46 - 12, INK, 1.5)
t(rx, top3 - 30, "real bill = 100%", 13, fill=MID, anchor="ma", kind="mono")
line(64, 1040, 1536, 1040, INK, 1.5)
t(64, 1048, "In enforce mode WalletGuard writes the exact cost to gen_ai.cost.*, and Sentry keeps it: 0% error ($0.036548 shown, $0.036548 real, 80 DeepSeek conversations).", 15, fill=INK)
img.save("/workspace/mlh/walletguard/assets/benchmark-results.png")
print("saved")

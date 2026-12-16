"""
棋譜（対局の記録）の形式。

対局を「ルール・対局者・結果・指し手」の 1 本の文字列で表す。URL にそのまま入れられるよう、
英数字と "." だけを使う（共有リンク `#kifu=...` に使う）。

    G1.<ルール>.<対局者>.<結果>[.<設定>].<指し手>

- ルール: n=入門編 s=初級編 c=中級編 j=上級編
- 対局者: 黒・白の順に 1 文字ずつ。p=人間、e/n/h=AI（弱い/ふつう/強い）
- 結果:   u=対局中。終局後は勝者（b=黒 w=白 x=引き分け）＋ 終局理由
          （s=帥を取った r=投了 d=千日手 l=手数上限 n=合法手なし
            t=時間切れ c=切断 … この 2 つはオンライン対戦だけ）
- 設定:   省略可。t<倍率> = AI同士の思考時間の倍率（t3=じっくり t6=とことん）。標準（1 倍）なら書かない
- 指し手: 次の手を区切りなしで並べる（先頭の 1 文字で長さが決まる）。座標は 0〜8 の 1 桁（行・列の順）
    m<行><列><行><列>          駒を動かす（取る・ツケる・ただの移動はその場の盤面で決まる）
    t<行><列><行><列>          敵駒の上にツケる
    b<行><列><行><列><段>      謀の寝返り（段 = ツケる前の移動先スタックで寝返らせる敵駒の位置。0=最下段）
    a<駒><行><列>              新（手駒を打つ）
    s<駒><行><列>              初期配置で駒を置く
    d                          初期配置の「済」

  駒は 1 文字の英大文字（PIECE_CODES）。

例: G1.n.ph.bs.m6454m2434...  （入門編・黒=人間・白=AI強い・黒が帥を取って勝ち）

この形式は保存済みの棋譜や共有リンクで使われ続けるため、変えるときは版（G1）を上げて古い版も読めるようにすること。

共有リンク（`?k=...`）には、同じ内容を短くした「共有用の形」（pack / unpack）を使う。
英数字と - _ だけなので、LINE などのアプリに貼っても途中で切れたり書き換えられたりしない。
parse はどちらの形も読める。
"""

from dataclasses import dataclass
from typing import List, Optional

from models.piece import PieceType

VERSION = "G1"

LEVEL_CODES = {"nyumon": "n", "shokyuu": "s", "chukyuu": "c", "joukyuu": "j"}
LEVEL_BY_CODE = {v: k for k, v in LEVEL_CODES.items()}

HUMAN = "human"
PLAYER_CODES = {HUMAN: "p", "easy": "e", "normal": "n", "hard": "h"}
PLAYER_BY_CODE = {v: k for k, v in PLAYER_CODES.items()}

WINNER_CODES = {"black": "b", "white": "w", None: "x"}
WINNER_BY_CODE = {v: k for k, v in WINNER_CODES.items()}
END_REASON_CODES = {
    "sui": "s", "resign": "r", "sennichite": "d", "move_limit": "l", "no_moves": "n",
    # オンライン対戦だけで起きる終わり方
    "timeout": "t", "disconnect": "c",
}
END_REASON_BY_CODE = {v: k for k, v in END_REASON_CODES.items()}

PIECE_CODES = {
    PieceType.SUI: "K", PieceType.TAI: "T", PieceType.CHU: "C", PieceType.SHO: "S",
    PieceType.SAM: "M", PieceType.YAR: "Y", PieceType.KIB: "U", PieceType.SHI: "N",
    PieceType.TOR: "F", PieceType.HYO: "H", PieceType.OZU: "O", PieceType.TSU: "Z",
    PieceType.YUM: "A", PieceType.BOU: "B",
}
PIECE_BY_CODE = {v: k for k, v in PIECE_CODES.items()}

# 先頭の文字 → 1 手の長さ
TOKEN_LENGTHS = {"m": 5, "t": 5, "b": 6, "a": 4, "s": 4, "d": 1}
# 対局の手（初期配置の手 s・d 以外）
PLAY_TOKENS = "mtba"

# 設定の欄: AI同士の思考時間の倍率
THINK_OPTIONS = {"t3": 3, "t6": 6}

# 1 局の手数の上限（初期配置の手を含む）。これより長い棋譜は受け付けない
# （再生の計算時間と再生結果の大きさを抑える。AI同士は 300 手で終わるので、ふつうの対局では届かない）
MAX_PLIES = 1000


# ── 1 手の記録 ────────────────────────────────────────────────────────────────

def move_token(fr: int, fc: int, tr: int, tc: int, action: str) -> str:
    # "capture" と "auto" は同じ結果になる（取るかツケるかは移動先の駒で決まる）
    return f"{'t' if action == 'tsuke_enemy' else 'm'}{fr}{fc}{tr}{tc}"


def boushou_token(fr: int, fc: int, tr: int, tc: int, target_index: int) -> str:
    return f"b{fr}{fc}{tr}{tc}{target_index}"


def arata_token(piece_type: PieceType, tr: int, tc: int) -> str:
    return f"a{PIECE_CODES[piece_type]}{tr}{tc}"


def setup_place_token(piece_type: PieceType, tr: int, tc: int) -> str:
    return f"s{PIECE_CODES[piece_type]}{tr}{tc}"


SETUP_DONE_TOKEN = "d"


# ── 棋譜全体 ──────────────────────────────────────────────────────────────────

@dataclass
class Kifu:
    level: str
    black: str                  # "human" / "easy" / "normal" / "hard"
    white: str
    finished: bool
    winner: Optional[str]       # "black" / "white" / None（引き分け・対局中）
    end_reason: Optional[str]
    moves: List[str]
    think_factor: int = 1       # AI同士の思考時間の倍率

    @property
    def mode(self) -> str:
        ais = [p for p in (self.black, self.white) if p != HUMAN]
        if len(ais) == 2:
            return "ai_vs_ai"
        return "ai" if ais else "pvp"

    @property
    def human_player(self) -> Optional[str]:
        """AI 対戦で人間が担当した側（それ以外は None）"""
        if self.mode != "ai":
            return None
        return "black" if self.black == HUMAN else "white"

    def encode(self) -> str:
        if self.finished:
            result = WINNER_CODES[self.winner] + END_REASON_CODES[self.end_reason]
        else:
            result = "u"
        players = PLAYER_CODES[self.black] + PLAYER_CODES[self.white]
        options = [f"t{self.think_factor}"] if self.think_factor != 1 else []
        return ".".join([VERSION, LEVEL_CODES[self.level], players, result, *options, "".join(self.moves)])

    def meta(self) -> dict:
        """一覧表示などに使う対局情報"""
        return {
            "level": self.level,
            "mode": self.mode,
            "black": self.black,
            "white": self.white,
            "finished": self.finished,
            "winner": self.winner,
            "end_reason": self.end_reason,
            "plies": len(self.moves),
            "moves": sum(1 for m in self.moves if m[0] in PLAY_TOKENS),
            "think_factor": self.think_factor,
        }


def _player_of(state, side: str) -> str:
    """その側の対局者（人間 or AI の強さ）。AI の強さの決め方は logic/ai/engine.py と同じ"""
    if state.mode == "ai_vs_ai" or (state.mode == "ai" and state.ai_player == side):
        per_side = state.ai_difficulty_black if side == "black" else state.ai_difficulty_white
        return per_side or state.ai_difficulty or "easy"
    return HUMAN


def from_state(state) -> Kifu:
    finished = bool(state.game_over and state.end_reason in END_REASON_CODES)
    return Kifu(
        level=state.level,
        black=_player_of(state, "black"),
        white=_player_of(state, "white"),
        finished=finished,
        winner=state.winner if finished else None,
        end_reason=state.end_reason if finished else None,
        moves=list(state.kifu),
        think_factor=state.think_factor,
    )


def parse(text: str) -> Kifu:
    """棋譜の文字列を読む（共有用の短い形も読める）。形式が正しくなければ ValueError（メッセージは画面に出せる日本語）"""
    text = text.strip()
    if text.startswith(PACK_VERSION):
        return unpack(text)
    parts = text.split(".")
    if len(parts) not in (5, 6) or parts[0] != VERSION:
        raise ValueError("棋譜の形式が正しくありません。")
    if len(parts) == 6:
        _, level_code, players, result, options, body = parts
        if options not in THINK_OPTIONS:
            raise ValueError("棋譜の設定が読み取れません。")
        think_factor = THINK_OPTIONS[options]
    else:
        _, level_code, players, result, body = parts
        think_factor = 1

    if level_code not in LEVEL_BY_CODE:
        raise ValueError("棋譜のルールが読み取れません。")
    if len(players) != 2 or any(c not in PLAYER_BY_CODE for c in players):
        raise ValueError("棋譜の対局者が読み取れません。")

    if result == "u":
        finished, winner, end_reason = False, None, None
    elif len(result) == 2 and result[0] in WINNER_BY_CODE and result[1] in END_REASON_BY_CODE:
        finished, winner, end_reason = True, WINNER_BY_CODE[result[0]], END_REASON_BY_CODE[result[1]]
    else:
        raise ValueError("棋譜の結果が読み取れません。")

    moves: List[str] = []
    i = 0
    while i < len(body):
        n = TOKEN_LENGTHS.get(body[i])
        token = body[i:i + n] if n else ""
        if not n or len(token) != n or not _token_ok(token):
            raise ValueError(f"棋譜の {len(moves) + 1} 手目が読み取れません。")
        moves.append(token)
        i += n
        if len(moves) > MAX_PLIES:
            raise ValueError(f"棋譜が長すぎます（{MAX_PLIES} 手まで）。")

    return Kifu(
        level=LEVEL_BY_CODE[level_code],
        black=PLAYER_BY_CODE[players[0]],
        white=PLAYER_BY_CODE[players[1]],
        finished=finished, winner=winner, end_reason=end_reason,
        moves=moves,
        think_factor=think_factor,
    )


def _is_coord(c: str) -> bool:
    return c in "012345678"


def _token_ok(token: str) -> bool:
    kind = token[0]
    if kind in "mt":
        return all(_is_coord(c) for c in token[1:])
    if kind == "b":
        return all(_is_coord(c) for c in token[1:5]) and token[5] in "012"
    if kind in "as":
        return token[1] in PIECE_BY_CODE and _is_coord(token[2]) and _is_coord(token[3])
    return kind == "d"


# ── 共有用の短い形（共有リンク ?k=... に入れる） ──────────────────────────────
#
#   <形の版 "1"><ルール><黒><白><勝者 or u><終局理由 or u><思考時間の倍率 1 桁><指し手>
#
# 見出しの文字はふつうの形と同じ（対局中は "uu"、倍率は 1 / 3 / 6）。
# 指し手は 1 手ずつビット列にして並べ、6 ビットずつ URL で使える文字（_B64）に置き換える。
# 先頭の数ビットで手の種類が決まる。マスは 行×9+列 の 7 ビット、駒は PIECE_CODES の並び順の 4 ビット
#   0     + 元 + 先          駒を動かす（m）            15 ビット
#   10    + 元 + 先          敵駒の上にツケる（t）       16 ビット
#   110   + 元 + 先 + 段     謀の寝返り（b。段は 2 ビット） 19 ビット
#   1110  + 駒 + マス        新（a）                    15 ビット
#   11110 + 駒 + マス        初期配置で駒を置く（s）     16 ビット
#   11111                    初期配置の済（d）            5 ビット
# 最後の文字の余りのビットは 0 で埋める（6 ビット未満の 0 は、どの手にもならないので読み飛ばす）

PACK_VERSION = "1"
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_PIECE_ORDER = list(PIECE_CODES.values())
_PACK_PREFIX = {"m": "0", "t": "10", "b": "110", "a": "1110", "s": "11110", "d": "11111"}


def _square_bits(r: str, c: str) -> str:
    return f"{int(r) * 9 + int(c):07b}"


def pack(k: Kifu) -> str:
    """棋譜を共有用の短い形にする"""
    result = WINNER_CODES[k.winner] + END_REASON_CODES[k.end_reason] if k.finished else "uu"
    head = PACK_VERSION + LEVEL_CODES[k.level] + PLAYER_CODES[k.black] + PLAYER_CODES[k.white] + result + str(k.think_factor)
    bits = []
    for t in k.moves:
        kind = t[0]
        bits.append(_PACK_PREFIX[kind])
        if kind in "mtb":
            bits.append(_square_bits(t[1], t[2]) + _square_bits(t[3], t[4]))
            if kind == "b":
                bits.append(f"{int(t[5]):02b}")
        elif kind in "as":
            bits.append(f"{_PIECE_ORDER.index(t[1]):04b}" + _square_bits(t[2], t[3]))
    body = "".join(bits)
    body += "0" * (-len(body) % 6)
    return head + "".join(_B64[int(body[i:i + 6], 2)] for i in range(0, len(body), 6))


def unpack(text: str) -> Kifu:
    """共有用の短い形を読む。形式が正しくなければ ValueError"""
    text = text.strip()
    if len(text) < 7 or text[0] != PACK_VERSION:
        raise ValueError("棋譜の形式が正しくありません。")
    level_code, black, white, w, r, factor = text[1:7]
    if level_code not in LEVEL_BY_CODE:
        raise ValueError("棋譜のルールが読み取れません。")
    if black not in PLAYER_BY_CODE or white not in PLAYER_BY_CODE:
        raise ValueError("棋譜の対局者が読み取れません。")
    if w + r == "uu":
        finished, winner, end_reason = False, None, None
    elif w in WINNER_BY_CODE and r in END_REASON_BY_CODE:
        finished, winner, end_reason = True, WINNER_BY_CODE[w], END_REASON_BY_CODE[r]
    else:
        raise ValueError("棋譜の結果が読み取れません。")
    if factor not in ("1", "3", "6"):
        raise ValueError("棋譜の設定が読み取れません。")

    try:
        bits = "".join(f"{_B64.index(c):06b}" for c in text[7:])
    except ValueError:
        raise ValueError("棋譜の指し手が読み取れません。")

    moves: List[str] = []
    pos = 0

    def take(n: int) -> int:
        nonlocal pos
        if pos + n > len(bits):
            raise ValueError(f"棋譜の {len(moves) + 1} 手目が読み取れません。")
        v = int(bits[pos:pos + n], 2)
        pos += n
        return v

    def square() -> str:
        v = take(7)
        if v > 80:
            raise ValueError(f"棋譜の {len(moves) + 1} 手目が読み取れません。")
        return f"{v // 9}{v % 9}"

    def piece() -> str:
        v = take(4)
        if v >= len(_PIECE_ORDER):
            raise ValueError(f"棋譜の {len(moves) + 1} 手目が読み取れません。")
        return _PIECE_ORDER[v]

    while "1" in bits[pos:] or len(bits) - pos >= 6:   # 末尾の 0 の余りは手ではない
        ones = 0
        while ones < 5 and take(1) == 1:
            ones += 1
        kind = "mtbasd"[ones]
        if kind in "mtb":
            token = kind + square() + square()
            if kind == "b":
                idx = take(2)
                if idx > 2:
                    raise ValueError(f"棋譜の {len(moves) + 1} 手目が読み取れません。")
                token += str(idx)
        elif kind in "as":
            token = kind + piece() + square()
        else:
            token = SETUP_DONE_TOKEN
        moves.append(token)
        if len(moves) > MAX_PLIES:
            raise ValueError(f"棋譜が長すぎます（{MAX_PLIES} 手まで）。")

    return Kifu(
        level=LEVEL_BY_CODE[level_code],
        black=PLAYER_BY_CODE[black], white=PLAYER_BY_CODE[white],
        finished=finished, winner=winner, end_reason=end_reason,
        moves=moves,
        think_factor=int(factor),
    )

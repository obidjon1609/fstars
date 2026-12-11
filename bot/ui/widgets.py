import json
import logging
import zlib
from typing import Any
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce
from bot.ui.telegram_ui import safe_answer


logger = logging.getLogger(__name__)

_WIDGET_CSS = (
    "*{box-sizing:border-box;margin:0;padding:0}"
    "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
    "padding:12px;transition:background .2s,color .2s}"
    "body.light{background:#fff;color:#111827;--card:#f3f4f6;--muted:#6b7280;--acc:#2563eb;--ok:#16a34a;--bd:#e5e7eb}"
    "body.dark{background:#18222d;color:#f3f4f6;--card:#212f3d;--muted:#9ca3af;--acc:#3b82f6;--ok:#22c55e;--bd:#2e3f52}"
    ".hd{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}"
    ".tt{font-size:15px;font-weight:700}"
    ".bg{font-size:11px;padding:3px 8px;border-radius:99px;background:var(--acc);color:#fff;font-weight:600}"
    ".gd{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}"
    ".cd{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:8px 10px}"
    ".lb{font-size:11px;color:var(--muted);margin-bottom:2px}"
    ".vl{font-size:14px;font-weight:700}"
    ".row{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}"
    ".ch{border:1px solid var(--bd);background:var(--card);color:inherit;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:600;cursor:pointer}"
    ".ch.on{background:var(--acc);color:#fff;border-color:var(--acc)}"
    ".bt{width:100%;border:0;border-radius:10px;padding:9px 12px;font-size:13px;font-weight:700;cursor:pointer;background:var(--acc);color:#fff}"
    ".bt.ok{background:var(--ok)}"
    ".bt:disabled{opacity:.6;cursor:wait}"
    ".nt{font-size:11px;color:var(--muted);text-align:center;margin-top:8px;min-height:14px}"
)

_STARS_CALC_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{_WIDGET_CSS}</style></head>
<body class="light">
<div class="hd"><span class="tt">⭐ Post Stars Kalkulyatori</span><span class="bg" id="pr">250 so'm/⭐</span></div>
<div class="row" id="ps"></div>
<div class="gd">
  <div class="cd"><div class="lb">Tanlangan miqdor</div><div class="vl" id="qt">50 ⭐</div></div>
  <div class="cd"><div class="lb">Jami summa</div><div class="vl" id="sm">12 500 so'm</div></div>
  <div class="cd"><div class="lb">Sizning balans</div><div class="vl" id="bl">0 so'm</div></div>
  <div class="cd"><div class="lb">Holat</div><div class="vl" id="st">—</div></div>
</div>
<div class="row">
  <button class="ch" id="m10">-10</button>
  <button class="ch" id="p10">+10</button>
  <button class="ch" id="p100">+100</button>
  <button class="ch" id="rf">🔄 Yangilash</button>
</div>
<button class="bt ok" id="go">⚡ Shu miqdorni ishlatish</button>
<div class="nt" id="nt"></div>
<script>
const W=window.TelegramWidget;
let d={{price:250,min:1,balance:0,qty:50}},q=50;
const fmt=n=>Math.round(n).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,' ');
const th=()=>{{document.body.className=(W.colorScheme==='dark'?'dark':'light');}};
const render=()=>{{
  try{{const p=JSON.parse(W.chatData||'{{}}');if(p.price)d=p;}}catch(_){{}}
  if(q<d.min)q=d.min;
  document.getElementById('pr').textContent=fmt(d.price)+" so'm/⭐";
  document.getElementById('qt').textContent=fmt(q)+' ⭐';
  const tot=q*d.price;
  document.getElementById('sm').textContent=fmt(tot)+" so'm";
  document.getElementById('bl').textContent=fmt(d.balance)+" so'm";
  document.getElementById('st').textContent=d.balance>=tot?'✅ Balans yetarli':'💳 Karta orqali';
  const ps=document.getElementById('ps');ps.innerHTML='';
  [10,50,100,250,500,1000].filter(v=>v>=d.min).forEach(v=>{{
    const b=document.createElement('button');b.className='ch'+(q===v?' on':'');b.textContent=v+'⭐';
    b.onclick=()=>{{q=v;render();}};ps.appendChild(b);
  }});
}};
W.onEvent('themeChanged',th);
W.onEvent('chatDataChanged',render);
th();render();
document.getElementById('m10').onclick=()=>{{q=Math.max(d.min,q-10);render();}};
document.getElementById('p10').onclick=()=>{{q=Math.min(1000000,q+10);render();}};
document.getElementById('p100').onclick=()=>{{q=Math.min(1000000,q+100);render();}};
const nt=document.getElementById('nt');
document.getElementById('rf').onclick=()=>{{
  nt.textContent='Yangilanmoqda...';
  W.request('stars_refresh').then(()=>{{nt.textContent='✅ Narx va balans yangilandi';}}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
document.getElementById('go').onclick=()=>{{
  nt.textContent='Yuborilmoqda...';
  W.request('stars_pick:'+q).then(r=>{{
    try{{const o=JSON.parse(r||'{{}}');nt.textContent=o.msg||'✅ Tanlandi';}}catch(_){{nt.textContent='✅ '+q+' ⭐ tanlandi';}}
  }}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
</script></body></html>"""

_CABINET_WIDGET_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{_WIDGET_CSS}</style></head>
<body class="light">
<div class="hd"><span class="tt">👤 Jonli Shaxsiy Kabinet</span><span class="bg" id="uid">ID</span></div>
<div class="gd">
  <div class="cd"><div class="lb">💰 Balans</div><div class="vl" id="bl">0 so'm</div></div>
  <div class="cd"><div class="lb">💸 Jami xarajat</div><div class="vl" id="sp">0 so'm</div></div>
  <div class="cd"><div class="lb">👥 Takliflar</div><div class="vl" id="rf">0 ta</div></div>
  <div class="cd"><div class="lb">⏳ Faol / NFT</div><div class="vl" id="ac">0 / 0</div></div>
</div>
<button class="bt" id="btn">🔄 Ma'lumotlarni yangilash</button>
<div class="nt" id="nt"></div>
<script>
const W=window.TelegramWidget;
const fmt=n=>Math.round(n).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,' ');
const th=()=>{{document.body.className=(W.colorScheme==='dark'?'dark':'light');}};
const render=()=>{{
  try{{
    const d=JSON.parse(W.chatData||'{{}}');
    document.getElementById('uid').textContent='#'+(d.user_id||'');
    document.getElementById('bl').textContent=fmt(d.balance||0)+" so'm";
    document.getElementById('sp').textContent=fmt(d.spent||0)+" so'm";
    document.getElementById('rf').textContent=(d.refs||0)+' ta';
    document.getElementById('ac').textContent=(d.pending||0)+' ta buyurtma';
  }}catch(_){{}}
}};
W.onEvent('themeChanged',th);
W.onEvent('chatDataChanged',render);
th();render();
document.getElementById('btn').onclick=()=>{{
  const nt=document.getElementById('nt');nt.textContent='Yangilanmoqda...';
  W.request('cab_refresh').then(()=>{{nt.textContent='✅ Yangilandi';}}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
</script></body></html>"""

_ORDERS_WIDGET_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{_WIDGET_CSS}
.or{{display:grid;grid-template-columns:1fr auto;gap:6px;padding:8px 10px;margin-bottom:6px;background:var(--card);border:1px solid var(--bd);border-radius:8px}}
.nm{{font-size:12px;font-weight:600}}.st{{font-size:11px;color:var(--muted)}}.am{{font-size:12px;font-weight:700;text-align:right}}
</style></head>
<body class="light">
<div class="hd"><span class="tt">📦 Buyurtmalarim</span><span class="bg" id="cnt">0</span></div>
<div id="list"></div>
<button class="bt" id="rf">🔄 Holatlarni yangilash</button>
<div class="nt" id="nt"></div>
<script>
const W=window.TelegramWidget;
const fmt=n=>Math.round(Number(n)||0).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,' ');
const labels={{pending:'Kutilmoqda',processing:'Jarayonda',completed:'Bajarildi',partial:'Qisman',rejected:'Rad etildi',api_failed:'Xatolik',review:'Tekshiruvda',cancelled:'Bekor qilindi'}};
const th=()=>{{document.body.className=(W.colorScheme==='dark'?'dark':'light');}};
const render=()=>{{
  let d={{orders:[]}};
  try{{d=JSON.parse(W.chatData||'{{}}');}}catch(_){{}}
  const list=document.getElementById('list');list.replaceChildren();
  const orders=Array.isArray(d.orders)?d.orders:[];
  document.getElementById('cnt').textContent=orders.length+' ta';
  if(!orders.length){{const empty=document.createElement('div');empty.className='nt';empty.textContent='Buyurtmalar topilmadi';list.appendChild(empty);return;}}
  orders.forEach(o=>{{
    const row=document.createElement('div');row.className='or';
    const info=document.createElement('div');
    const name=document.createElement('div');name.className='nm';name.textContent=o.item_title||o.order_type||'Buyurtma';
    const status=document.createElement('div');status.className='st';status.textContent=(labels[o.status]||o.status||'Holat noma’lum')+' · '+String(o.order_uid||'').slice(-8);
    const amount=document.createElement('div');amount.className='am';amount.textContent=fmt(o.amount_uzs)+' so‘m';
    info.append(name,status);row.append(info,amount);list.appendChild(row);
  }});
}};
W.onEvent('themeChanged',th);W.onEvent('chatDataChanged',render);th();render();
document.getElementById('rf').onclick=()=>{{
  const nt=document.getElementById('nt');nt.textContent='Yangilanmoqda...';
  W.request('orders_refresh').then(()=>{{nt.textContent='✅ Yangilandi';}}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
</script></body></html>"""

_ADMIN_STATS_WIDGET_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{_WIDGET_CSS}</style></head>
<body class="light">
<div class="hd"><span class="tt">📊 Admin Jonli Panel</span><span class="bg" id="ap">Avtonarx</span></div>
<div class="gd">
  <div class="cd"><div class="lb">👥 Foydalanuvchilar</div><div class="vl" id="us">0</div></div>
  <div class="cd"><div class="lb">📦 Bugungi / Jami</div><div class="vl" id="or">0 / 0</div></div>
  <div class="cd"><div class="lb">💵 Bugungi tushum</div><div class="vl" id="tr">0 so'm</div></div>
  <div class="cd"><div class="lb">⭐ Post Star narxi</div><div class="vl" id="pr">250 so'm</div></div>
</div>
<div class="row">
  <button class="ch" id="rf">🔄 Yangilash</button>
  <button class="ch on" id="tg">🤖 Avtonarx ON/OFF</button>
</div>
<div class="nt" id="nt"></div>
<script>
const W=window.TelegramWidget;
const fmt=n=>Math.round(n).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,' ');
const th=()=>{{document.body.className=(W.colorScheme==='dark'?'dark':'light');}};
const render=()=>{{
  try{{
    const d=JSON.parse(W.chatData||'{{}}');
    document.getElementById('us').textContent=fmt(d.users||0);
    document.getElementById('or').textContent=fmt(d.today_orders||0)+' / '+fmt(d.total_orders||0);
    document.getElementById('tr').textContent=fmt(d.today_rev||0)+" so'm";
    document.getElementById('pr').textContent=fmt(d.star_price||0)+" so'm";
    document.getElementById('ap').textContent=d.auto_price?'Avtonarx: ON':'Avtonarx: OFF';
  }}catch(_){{}}
}};
W.onEvent('themeChanged',th);
W.onEvent('chatDataChanged',render);
th();render();
const nt=document.getElementById('nt');
document.getElementById('rf').onclick=()=>{{
  nt.textContent='Yangilanmoqda...';
  W.request('adm_refresh').then(()=>{{nt.textContent='✅ Statistika yangilandi';}}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
document.getElementById('tg').onclick=()=>{{
  nt.textContent='Almashtirilmoqda...';
  W.request('adm_toggle_auto').then(()=>{{nt.textContent='✅ Avtonarx holati o\\'zgardi';}}).catch(e=>{{nt.textContent='Xato: '+(e.code||e);}});
}};
</script></body></html>"""


def validate_widget_size(html_code: str) -> bool:
    raw = html_code.encode("utf-8")
    compressed = zlib.compress(raw, level=9)
    return len(raw) <= 32768 and len(compressed) <= 4096


async def _send_widget_safe(
    message: Message,
    html_code: str,
    chat_data: dict[str, Any],
    caption: str,
    fallback_html: str,
    height: int = 260,
    message_effect_id: str | None = None,
) -> Message:
    if message.chat.type != "private":
        return await safe_answer(message, fallback_html)
    if not validate_widget_size(html_code):
        logger.error("Widget HTML exceeded Bot API size limit")
        return await safe_answer(message, fallback_html)
    try:
        return await message.bot.send_widget(
            chat_id=message.chat.id,
            html=html_code,
            height=height,
            chat_data=json.dumps(chat_data, separators=(",", ":")),
            caption=caption,
            allow_queries=True,
            message_effect_id=message_effect_id,
        )
    except TelegramAPIError as exc:
        logger.warning("send_widget failed, using fallback text: %s", exc)
    except Exception as exc:
        logger.warning("Unexpected send_widget error: %s", exc)
    return await safe_answer(message, fallback_html)


async def send_stars_calculator_widget(
    message: Message, price: int, min_stars: int, balance: float
) -> Message:
    data = {
        "price": price,
        "min": min_stars,
        "balance": round(balance),
    }
    fallback = (
        f"{ce('star')} <b>Post Stars Kalkulyatori</b>\n\n"
        f"1 ⭐ narxi: <b>{price:,} so‘m</b>\n"
        f"Minimal miqdor: <b>{min_stars}</b>\n"
        f"Balansingiz: <b>{balance:,.0f} so‘m</b>"
    )
    return await _send_widget_safe(
        message,
        _STARS_CALC_HTML,
        data,
        caption=f"{ce('star')} <b>Interaktiv Post Stars kalkulyatori</b>",
        fallback_html=fallback,
        height=275,
    )


async def send_cabinet_widget(
    message: Message,
    user: dict[str, Any],
    pending_orders: int,
) -> Message:
    data = {
        "user_id": int(user["user_id"]),
        "balance": round(float(user.get("balance", 0))),
        "spent": round(float(user.get("total_spent", 0))),
        "refs": int(user.get("referrals_count", 0)),
        "pending": pending_orders,
    }
    fallback = (
        f"{ce('user')} <b>Shaxsiy kabinet</b>\n\n"
        f"💰 Balans: <b>{data['balance']:,} so‘m</b>\n"
        f"💸 Jami xarajat: <b>{data['spent']:,} so‘m</b>\n"
        f"👥 Takliflar: <b>{data['refs']} ta</b>"
    )
    return await _send_widget_safe(
        message,
        _CABINET_WIDGET_HTML,
        data,
        caption=f"{ce('chart')} <b>Interaktiv kabinet vidjeti</b>",
        fallback_html=fallback,
        height=245,
        message_effect_id=EFFECT_CELEBRATION,
    )


async def send_orders_widget(
    message: Message, orders: list[dict[str, Any]]
) -> Message:
    payload = {
        "orders": [
            {
                "order_uid": str(order["order_uid"]),
                "order_type": str(order["order_type"]),
                "item_title": str(order.get("item_title") or order["order_type"]),
                "amount_uzs": int(order["amount_uzs"]),
                "status": str(order["status"]),
            }
            for order in orders[:10]
        ]
    }
    fallback = (
        f"{ce('bag')} <b>Buyurtmalar vidjeti</b>\n\n"
        f"So‘nggi buyurtmalar: <b>{len(payload['orders'])} ta</b>\n"
        "To‘liq ro‘yxat uchun /orders buyrug‘idan foydalaning."
    )
    return await _send_widget_safe(
        message,
        _ORDERS_WIDGET_HTML,
        payload,
        caption=f"{ce('bag')} <b>Buyurtmalar jonli vidjeti</b>",
        fallback_html=fallback,
        height=330,
    )


async def send_admin_stats_widget(
    message: Message,
    total_users: int,
    stats: dict[str, int],
    star_price: int,
    auto_price: bool,
) -> Message:
    data = {
        "users": total_users,
        "today_orders": stats["today_orders"],
        "total_orders": stats["total_orders"],
        "today_rev": stats["today_revenue"],
        "star_price": star_price,
        "auto_price": auto_price,
    }
    fallback = (
        f"{ce('chart')} <b>Admin Statistika</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{total_users:,}</b>\n"
        f"📦 Bugungi buyurtmalar: <b>{stats['today_orders']:,}</b>\n"
        f"💵 Bugungi tushum: <b>{stats['today_revenue']:,} so‘m</b>"
    )
    return await _send_widget_safe(
        message,
        _ADMIN_STATS_WIDGET_HTML,
        data,
        caption=f"{ce('laptop')} <b>Admin jonli boshqaruv vidjeti</b>",
        fallback_html=fallback,
        height=245,
    )

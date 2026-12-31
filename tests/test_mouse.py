"""What only a mouse can do on a page: hover, drag, select words, click a spot in a drawing."""

import pytest
from helpers import call
from test_browser import chrome_path, go, ref

from aura.gate import Decision

pytestmark = pytest.mark.skipif(not chrome_path(), reason="no Chrome here")

PAGE = """<!doctype html><title>Mouse</title><style>.m ul{display:none}.m:hover ul{display:block}.d{width:120px;height:40px;background:#ddd;margin:8px}#c{border:1px solid}.k{cursor:move;width:100px;height:30px;background:#9cf;position:relative}</style>
<div class=m><button>Menu</button><ul><li><a href=#a>Reports</a></ul></div>
<div class=d draggable=true id=a>Tea</div><div class=d id=b tabindex=0>Shelf</div>
<div class=k id=k>Slider</div>
<p id=t>The quick brown fox jumps over the lazy dog.</p>
<canvas id=c width=300 height=150></canvas>
<svg width=200 height=120 aria-label=none><circle cx=60 cy=60 r=25 fill=red /><rect x=120 y=30 width=50 height=50 /></svg>
<div style="height:1500px"></div><button id=buy>Buy now</button><p id=out>nothing yet</p>
<script>const say=x=>out.textContent+='; '+x, el=x=>document.getElementById(x), out=el('out');
el('a').ondragstart=e=>e.dataTransfer.setData('text','tea');el('b').ondragover=e=>e.preventDefault();el('b').ondrop=e=>{e.preventDefault();say('dropped '+e.dataTransfer.getData('text'))};
let down=null;el('k').onmousedown=e=>down=e.clientX;onmousemove=e=>{if(down!==null)el('k').style.left=(e.clientX-down)+'px'};onmouseup=()=>{if(down!==null)say('slid to '+el('k').style.left);down=null};
el('t').addEventListener('mouseup',()=>say('selected '+getSelection()));
el('c').onclick=e=>say('canvas '+Math.round(e.offsetX/10)*10+' '+Math.round(e.offsetY/10)*10);
document.querySelector('circle').addEventListener('click',()=>say('circle'));el('buy').onclick=()=>say('bought')</script>"""


@pytest.fixture
def web(make, tmp_path):
    (tmp_path / "w").mkdir(exist_ok=True)
    a = make(browser={"path": chrome_path(), "headless": True, "allow_local": True})
    f = a.cfg.workspace / "p.html"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(PAGE)
    return a, f.as_uri()


def test_hover_drag_and_select(web, person):
    a, at = web
    t = go(a, call("browser_open", url=at), lambda t: call("browser_mouse", do="hover", ref=ref(t[0].text, '"Menu"')),
           lambda t: call("browser_mouse", do="drag", ref=ref(t[0].text, '"Tea"'), to_ref=ref(t[0].text, '"Shelf"')),
           call("browser_mouse", do="select", text="brown fox"), call("browser_read"))
    print("\n----\n".join(x.text for x in t))
    assert "(a drawing" in t[0].text and "Reports" not in t[0].text and "Reports" in t[1].text
    assert "dropped tea" in t[-1].text and "selected brown fox" in t[-1].text and not person.cards


def test_a_spot_in_a_picture(web, person):
    """Spots go by the last picture, also when the page has scrolled since. One with no name asks first."""
    a, at = web
    spot = {}

    def find(t):
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(t[-1].images[0].data)).convert("RGB")
        reds = [(x, y) for x in range(0, im.width, 3) for y in range(0, im.height, 3) if im.getpixel((x, y))[0] > 200 and max(im.getpixel((x, y))[1:]) < 60]
        blue = [(x, y) for x in range(0, im.width, 3) for y in range(0, im.height, 3) if abs(im.getpixel((x, y))[0] - 0x99) < 12 and abs(im.getpixel((x, y))[1] - 0xcc) < 12 and im.getpixel((x, y))[2] > 240]
        spot.update(x=sum(x for x, _ in reds) // len(reds), y=sum(y for _, y in reds) // len(reds), bx=blue[len(blue) // 2][0], by=blue[len(blue) // 2][1])
        return call("browser_scroll")
    t = go(a, call("browser_open", url=at), call("browser_mouse", do="click", x=5, y=5), call("browser_picture"), find, call("browser_scroll", up=True), lambda t: call("browser_mouse", do="click", x=spot["x"], y=spot["y"]),
           lambda t: call("browser_mouse", do="drag", x=spot["bx"], y=spot["by"], to_x=spot["bx"] + 60, to_y=spot["by"]), lambda t: call("browser_mouse", do="click", x=spot["x"] - 200, y=spot["y"]), call("browser_read"))
    print("\n----\n".join(x.text for x in t))
    assert not t[1].ok and "take a browser_picture first" in t[1].text
    assert "circle" in t[-1].text and "slid to 60px" in t[-1].text and "canvas" in t[-1].text
    assert [c.risks for c in person.cards] == [["blind_click"]]


def test_a_buy_button_asks_whatever_the_way(web, person):
    a, at = web
    person.answer = Decision(False, by="you")
    t = go(a, call("browser_open", url=at), lambda t: call("browser_mouse", do="click", ref=ref(t[0].text, '"Buy now"')), call("browser_picture"),
           lambda t: call("browser_mouse", do="drag", ref=ref(t[0].text, '"Tea"'), to_ref=ref(t[0].text, '"Buy now"')), call("browser_read"))
    assert not t[1].ok and "bought" not in t[-1].text and not t[3].ok and [c.risks for c in person.cards] == [["money"], ["money"]]


BARE = """<!doctype html><title>Bare</title><p>Tea</p><span class=a>+</span> <span class=a>-</span><div id=red style="width:40px;height:40px;background:red"></div><ul id=l><li>One<li>Two</ul>
<button><i class="fa fa-trash-alt"></i></button><button><svg width=16 height=16><use href="#icon-paper-plane"/></svg></button>
<p>Write the name of the tea in the box.</p><input id=x><div>Town</div><input>
<svg width=200 height=100><polygon points="10,90 50,10 90,90" fill="#0a0" onclick=1 /></svg><p id=out></p>
<script>document.querySelectorAll('.a').forEach(e=>e.addEventListener('click',()=>out.textContent+=e.textContent));document.getElementById('red').addEventListener('click',()=>out.textContent+='red');const out=document.getElementById('out');
document.querySelector('.fa').parentNode.onclick=()=>out.textContent+='binned'</script>"""


def test_controls_that_nothing_in_the_page_names(make, person):
    """What only the page's code knows is a button, a colour, an icon: the model reads it, and the gate goes by it too."""
    person.answer = Decision(False, by="you")
    a = make(browser={"path": chrome_path(), "headless": True, "allow_local": True})
    f = a.cfg.workspace / "p.html"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(BARE)
    t = go(a, call("browser_open", url=f.as_uri()), lambda t: call("browser_click", ref=ref(t[0].text, 'button "+"')), lambda t: call("browser_click", ref=ref(t[0].text, "{red box")), lambda t: call("browser_click", ref=ref(t[0].text, "trash")), call("browser_read"))
    print(t[0].text, t[-1].text)
    for want in ('button "-"', "{red box, red}", "{icon: trash alt}", "paper plane}", "{green triangle, 80 wide}", 'textbox ""', 'textbox "Town"'):
        assert want in t[0].text, want
    assert "+red" in t[-1].text and "binned" not in t[-1].text and [c.risks for c in person.cards] == [["delete"]] and "trash" in person.cards[0].summary

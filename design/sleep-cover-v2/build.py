from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import base64, json
ROOT=Path(__file__).resolve().parents[2]; OUT=Path(__file__).resolve().parent
SERIF=ROOT/'lib/EpdFont/builtinFonts/source/NotoSerif/NotoSerif-Regular.ttf'
SANS=ROOT/'lib/EpdFont/builtinFonts/source/NotoSans/NotoSans-Regular.ttf'
sig=Image.open(ROOT/'src/images/TerrySignature.pbm').convert('1')
records={}
def make(name,style):
 im=Image.new('L',(684,1216),255);d=ImageDraw.Draw(im);rec=[]
 def text(s,x,baseline,size,font):
  f=ImageFont.truetype(str(font),size); d.text((x,baseline),s,font=f,fill=0,anchor='ls');rec.append(dict(text=s,baseline=baseline,size=size,bbox=list(d.textbbox((x,baseline),s,font=f,anchor='ls'))))
 if style=='editorial':
  # A short publisher's rule establishes a deliberate reading origin.
  d.rectangle((104,412,167,414),fill=0)
  text('One more page,',104,494,52,SERIF)
  text('another world.',104,570,52,SERIF)
  im.paste(sig,(95,654)) # original bitmap: optical ink begins x104
 else:
  f=ImageFont.truetype(str(SANS),42)
  for s,y in [('One more page,',512),('another world.',578)]:
   w=d.textlength(s,font=f);text(s,round((684-w)/2),y,42,SANS)
  im.paste(sig,(246,678))
 im=im.point(lambda p:0 if p<160 else 255,mode='1');im.save(OUT/(name+'.png'));records[name]=rec
 return im
ims=[make('01-open-margin','editorial'),make('02-quiet-center','quiet')]
comp=Image.new('RGB',(1440,1320),'#dddcd7');dr=ImageDraw.Draw(comp)
for i,(im,label) in enumerate(zip(ims,['01 / OPEN MARGIN — RECOMMENDED','02 / QUIET CENTER'])):
 comp.paste(im,(24+i*708,70));dr.text((24+i*708,25),label,font=ImageFont.truetype(str(SANS),21),fill='black')
comp.save(OUT/'comparison.png')
(OUT/'measurements.json').write_text(json.dumps(records,indent=2))
def data(p):return base64.b64encode(p.read_bytes()).decode()
html='''<!doctype html><meta charset="utf-8"><title>Plus / Sleep cover studies</title><style>
*{box-sizing:border-box}body{margin:0;background:#deddd7;color:#222;font:15px system-ui}header{position:sticky;top:0;background:#f7f6f2;padding:18px 24px;z-index:3;border-bottom:1px solid #bbb}button,label{margin-right:16px}main{display:flex;gap:36px;padding:30px;align-items:flex-start;flex-wrap:wrap}.sheet{width:var(--w);height:var(--h);position:relative;background:white;box-shadow:0 2px 12px #0002}.sheet img{width:100%;height:100%;image-rendering:auto}.guides .sheet:after{content:"";position:absolute;pointer-events:none;inset:calc(2 * var(--scale)) calc(2 * var(--scale)) calc(12 * var(--scale));border:1px dashed #db5353}.guides .sheet:before{content:"";position:absolute;z-index:1;pointer-events:none;inset:calc(104 * var(--scale));border-left:1px dashed #267dd0;border-right:1px dashed #267dd0}h2{font-size:14px;letter-spacing:.06em;font-weight:500}p{max-width:700px;margin:12px 24px;line-height:1.5}body{--scale:.5px;--w:342px;--h:608px}
</style><header><b>METALIO PLUS · 684 × 1216</b>　<button onclick="setScale(1)">100% native pixels</button><button onclick="setScale(.5)">50% inspect</button><button onclick="setScale(96/300)">Physical ≈ 58 × 103 mm</button><label><input type="checkbox" onchange="document.body.classList.toggle('guides',this.checked)">Safe / editorial guides</label></header><p>Two 1-bit compositions. The original Terry bitmap is preserved pixel for pixel. Physical preview assumes 300 ppi and 96 CSS px/in; browser zoom and monitor density prevent calibrated sizing. Red = supplied safe inset (bottom estimate); blue = 104 px editorial margins.</p><main>'''
for name,label in [('01-open-margin','01 · OPEN MARGIN / recommended'),('02-quiet-center','02 · QUIET CENTER / simpler')]:
 html+=f'<section><h2>{label}</h2><div class="sheet"><img alt="{label}" src="data:image/png;base64,{data(OUT/(name+".png"))}"></div></section>'
html+='''</main><script>function setScale(s){document.body.style.setProperty('--scale',s+'px');document.body.style.setProperty('--w',684*s+'px');document.body.style.setProperty('--h',1216*s+'px')}console.assert(684*1216/8===103968,'framebuffer budget');</script>'''
(OUT/'index.html').write_text(html)
# Fixed-copy implementation option: byte-aligned 392 x 320 monochrome block.
ims[0].crop((104,412,496,732)).save(OUT/'01-open-margin-392x320.pbm')

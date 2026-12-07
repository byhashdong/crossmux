"""Compile the production UITheme method; compare its actual pixels to approved art.

Requires Pillow only for offline PNG/PBM comparison, never in firmware.
"""
from pathlib import Path
import subprocess
import tempfile
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
source = (ROOT / 'src/components/UITheme.cpp').read_text()
start = source.index('void UITheme::drawSleepSlogan(')
end = source.index('\n}\n', start) + 2
method = source[start:end]
gfx_source = (ROOT / 'lib/GfxRenderer/GfxRenderer.cpp').read_text()
rotation_start = gfx_source.index('static inline void rotateCoordinates(')
rotation_end = gfx_source.index('\n}\n', rotation_start) + 2
rotation_method = gfx_source[rotation_start:rotation_end]
code = r''' 
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include "src/images/OpenMarginSleepCover.h"
#include "src/images/TerrySignature.h"
constexpr int UI_12_FONT_ID=12, UI_10_FONT_ID=10;
struct Rect {int x,y,width,height;};
struct GfxRenderer {
 enum Orientation {Portrait,LandscapeClockwise,PortraitInverted,LandscapeCounterClockwise};
 int rotation=0; Rect safe{2,2,680,1202};
 mutable int liveText=0; mutable std::vector<unsigned char> pixels=std::vector<unsigned char>(684*1216,255);
 struct PixelScope {explicit PixelScope(const GfxRenderer&) {}};
 int getLineHeight(int)const{return 30;}
 void clearScreen()const{std::fill(pixels.begin(),pixels.end(),255);}
 void drawPixel(int x,int y,bool black)const;

};
struct UITheme {
 static Rect getContentArea(const GfxRenderer&r){return r.safe;}
 static void drawCenteredText(const GfxRenderer&r,Rect,int,int,const char*){++r.liveText;}
 static void drawSleepSlogan(const GfxRenderer&,const char*);
};
'''
code += rotation_method
code += r'''
void GfxRenderer::drawPixel(int x,int y,bool black)const{
 assert(x>=safe.x && x<safe.x+safe.width && y>=safe.y && y<safe.y+safe.height);
 int px=0,py=0;
 rotateCoordinates(static_cast<Orientation>(rotation),x,y,&px,&py,1216,684);
 assert(px>=0 && px<1216 && py>=0 && py<684);
 pixels[py*1216+px]=black?0:255;
}
'''
code += method
code += r'''
int main(int argc,char**argv){
 assert(argc==2);
 for(int rotation=0;rotation<4;++rotation){
  GfxRenderer r;r.rotation=rotation;
  if(rotation%2)r.safe={2,2,1202,680};
  UITheme::drawSleepSlogan(r,"One more page, another world.");assert(r.liveText==0);
  char name[1024];std::snprintf(name,sizeof(name),"%s/rotation-%d.raw",argv[1],rotation);
  FILE*f=std::fopen(name,"wb");assert(f);assert(std::fwrite(r.pixels.data(),1,r.pixels.size(),f)==r.pixels.size());std::fclose(f);
  for(auto&pixel:r.pixels)pixel^=255;
  std::snprintf(name,sizeof(name),"%s/dark-%d.raw",argv[1],rotation);
  f=std::fopen(name,"wb");assert(f);std::fwrite(r.pixels.data(),1,r.pixels.size(),f);std::fclose(f);
 }
 for(Rect safe: {Rect{2,2,100,100},Rect{2,2,392,320},Rect{2,2,0,0}}){
  GfxRenderer r;r.safe=safe;UITheme::drawSleepSlogan(r,"One more page, another world.");
 }
 GfxRenderer r;UITheme::drawSleepSlogan(r,"Localized or updated copy");assert(r.liveText==1);
 UITheme::drawSleepSlogan(r,nullptr);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    (tmp/'test.cpp').write_text(code)
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(ROOT),str(tmp/'test.cpp'),'-o',str(tmp/'test')],check=True)
    subprocess.run([str(tmp/'test'),str(tmp)],check=True)
    approved=Image.open(ROOT/'design/sleep-cover-v2/01-open-margin.png').convert('L')
    crop=Image.open(ROOT/'design/sleep-cover-v2/01-open-margin-392x320.pbm').convert('L')
    assert approved.size==(684,1216)
    for rotation in range(4):
        safe_w,safe_h=(680,1202) if rotation%2==0 else (1202,680)
        left=min((safe_w*15+50)//100,safe_w-392)+2
        top=min((safe_h*410+601)//1202,safe_h-320)+2
        expected=Image.new('L',(684,1216) if rotation%2==0 else (1216,684),255)
        expected.paste(crop,(left,top))
        if rotation==0:
            assert expected.tobytes()==approved.tobytes(), 'Native composition differs from approval'
        # Production panel-memory mapping uses a 1216 x 684 native panel.
        if rotation != 3:
            expected=expected.transpose({0:Image.Transpose.ROTATE_90,1:Image.Transpose.ROTATE_180,2:Image.Transpose.ROTATE_270}[rotation])
        actual=(tmp/f'rotation-{rotation}.raw').read_bytes()
        assert actual==expected.tobytes(),f'Rotation {rotation} differs'
        assert (tmp/f'dark-{rotation}.raw').read_bytes()==bytes(p^255 for p in actual)
print('PASS: production Open Margin native pixels, four rotations, polarity, bounds and copy fallback')

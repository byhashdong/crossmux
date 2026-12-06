"""Compile the production sleep entry/default methods against recording collaborators."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
source = (ROOT / 'src/activities/boot_sleep/SleepActivity.cpp').read_text()

def method(signature):
    start = source.index(signature)
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]

code = r'''
#include <cassert>
#include <cstdint>
#include <vector>
struct HalDisplay {enum {FULL_REFRESH=1,HALF_REFRESH=2}; bool inverted=false; bool isInverted(){return inverted;} void setInverted(bool v){inverted=v;}} display;
struct GfxRenderer {
 enum class PixelSpace {Theme}; enum class Orientation {Portrait};
 struct PixelScope {PixelScope(GfxRenderer&,PixelSpace=PixelSpace::Theme){}};
 mutable std::vector<int> refreshes; mutable int inversions=0;
 void invertScreen()const{++inversions;} void clearScreen()const{} void setOrientation(Orientation){}
 void displayBuffer(int v)const{refreshes.push_back(v);}
};
struct CrossPointSettings {
 enum SLEEP_SCREEN_MODE {DARK,LIGHT,CUSTOM,COVER,BLANK,COVER_CUSTOM,QUICK_RESUME,TRANSPARENT,TRANSPARENT_CUSTOM=TRANSPARENT,COVER_TRANSPARENT};
 enum QUICK_RESUME_SLEEP_SCREEN {QUICK_RESUME_NEVER,QUICK_RESUME_AFTER_TIMEOUT};
 uint8_t sleepScreen=DARK; int quickResumeSleepScreen=0,orientation=0;
} SETTINGS;
struct {bool lastSleepFromReader=false;} APP_STATE;
namespace sleepCover {bool success=true; bool recover(){return success;}}
namespace ReaderUtils {void applyOrientation(GfxRenderer&,int){}}
enum {STR_ENTERING_SLEEP=0,STR_SLEEPING=1,STR_SLEEP_SLOGAN=2,STR_SLEEP_SIGNATURE=3};
const char* tr(int){return "text";}
struct Theme {mutable int popups=0,splashes=0;void drawPopup(GfxRenderer&r,const char*)const{++popups;r.displayBuffer(9);}void drawSplash(GfxRenderer&,const char*)const{++splashes;}} GUI;
struct UITheme {static void drawSleepSlogan(GfxRenderer&,const char*){}};
void drawSleepPopupPreservingFrame(GfxRenderer&r){GUI.drawPopup(r,"");}
void releaseSdFontCachesForDecode(GfxRenderer&){}
struct Activity {void onEnter(){}};
[[maybe_unused]] constexpr auto kSleepClean=HalDisplay::HALF_REFRESH;
struct SleepActivity:Activity {
 GfxRenderer& renderer; bool fromTimeout=false; mutable int path=0;
 SleepActivity(GfxRenderer&r):renderer(r){}
 void onEnter();void renderDefaultSleepScreen()const;
 void renderCustomSleepScreen()const{path=1;}
 void renderCoverSleepScreen()const{path=2;}
 void renderLastScreenSleepScreen()const{path=3;}
 void renderTransparentCustomSleepScreen()const{path=4;}
 void renderBlankSleepScreen()const{path=5;}
};
'''
code += method('void SleepActivity::onEnter()') + '\n'
code += method('void SleepActivity::renderDefaultSleepScreen() const') + '\n'
code += r'''
int main(){
 for(int mode=0;mode<=8;++mode){
  SETTINGS.sleepScreen=mode;SETTINGS.quickResumeSleepScreen=0;APP_STATE.lastSleepFromReader=false;
  GUI={};display={};GfxRenderer r;SleepActivity a(r);a.onEnter();
  if(mode<=1){
#if FREEINK_DEVICE_METALIO_EINK4_PLUS
   assert(r.refreshes==std::vector<int>{HalDisplay::FULL_REFRESH});assert(GUI.popups==0);assert(GUI.splashes==0);
#else
   assert((r.refreshes==std::vector<int>{9,HalDisplay::HALF_REFRESH}));assert(GUI.splashes==1);
#endif
   assert(r.inversions==(mode==0));assert(a.path==0);
  }else if(mode==6){assert(a.path==3);assert(r.refreshes.empty());}
  else if(mode==7||mode==8){assert(a.path==(mode==7?4:2));assert(r.refreshes==std::vector<int>{9});}
  else {
#if FREEINK_DEVICE_METALIO_EINK4_PLUS
   assert((r.refreshes==std::vector<int>{9,HalDisplay::FULL_REFRESH}));
#else
   assert(r.refreshes==std::vector<int>{9});
#endif
   assert(a.path==(mode==2||mode==5?1:mode==3?2:5));
  }
 }
 // Timeout Quick Resume must precede the Plus default early return.
 for(int mode:{0,1}){SETTINGS.sleepScreen=mode;SETTINGS.quickResumeSleepScreen=1;GfxRenderer r;SleepActivity a(r);a.fromTimeout=true;a.onEnter();assert(a.path==3);assert(r.refreshes.empty());}
 // COVER_CUSTOM still selects the reader cover when entered from a reader.
 SETTINGS.quickResumeSleepScreen=0;SETTINGS.sleepScreen=5;APP_STATE.lastSleepFromReader=true;
 GfxRenderer r;SleepActivity a(r);a.onEnter();assert(a.path==2);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    cpp = Path(tmp) / 'sleep.cpp'
    cpp.write_text(code)
    for plus in (0, 1):
        exe = Path(tmp) / f'sleep-{plus}'
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', f'-DFREEINK_DEVICE_METALIO_EINK4_PLUS={plus}', '-DFREEINK_DEVICE_READPICO=0', str(cpp), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
print('PASS: production sleep routing and refresh ownership, Plus and shared target')

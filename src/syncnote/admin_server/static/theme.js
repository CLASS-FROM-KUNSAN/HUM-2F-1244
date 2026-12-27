/* 라이트·다크. 기본은 기기 설정을 따르고, 고른 것은 이 브라우저에만 기억함.
   깜빡이지 않게 head 에서 바로 실행하고, 고르는 칸은 화면이 만들어진 뒤에 넣음 */
"use strict";
(()=>{
const KEY="theme",NAMES=[["auto","자동"],["light","라이트"],["dark","다크"]],root=document.documentElement,sys=matchMedia("(prefers-color-scheme:light)");
const saved=()=>{try{const v=localStorage.getItem(KEY);return v==="light"||v==="dark"?v:"auto"}catch{return "auto"}};
let now=saved();
function apply(){
  root.dataset.theme=now==="auto"?(sys.matches?"light":"dark"):now;
  let m=document.querySelector("meta[name=theme-color]");if(!m){m=document.createElement("meta");m.name="theme-color";document.head.append(m)}
  m.content=getComputedStyle(root).getPropertyValue("--bg").trim();
  document.querySelectorAll("[name=theme]").forEach(x=>x.checked=x.value===now);
}
apply();
sys.addEventListener("change",apply);
addEventListener("pageshow",apply);      // 뒤로 가기로 되살린 화면: 그사이 기기 설정이 바뀌었을 수 있음
addEventListener("storage",e=>{if(e.key===KEY||e.key===null){now=saved();apply()}});      // 다른 탭에서 바꿈
document.addEventListener("DOMContentLoaded",()=>{
  const box=document.createElement("div"),t=document.createElement("span"),g=document.createElement("div"),main=document.querySelector("main");
  box.className="theme";t.id="theme-h";t.textContent="화면 모드";g.className="pick three";g.setAttribute("role","radiogroup");g.setAttribute("aria-labelledby",t.id);
  g.append(...NAMES.map(([v,name])=>{const l=document.createElement("label"),x=document.createElement("input"),s=document.createElement("span");
    x.type="radio";x.name="theme";x.value=v;x.addEventListener("change",()=>{now=v;try{localStorage.setItem(KEY,v)}catch{/* 이 화면에서만 */}apply()});s.textContent=name;l.append(x,s);return l}));
  box.append(t,g);main.insertBefore(box,main.querySelector(".save,dialog"));apply();
});
})();

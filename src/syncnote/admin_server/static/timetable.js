/* POST /api/courses {수업 창의 칸들,list} → {verdict,items}. 과목을 고르고 견주는 일은 서버(eclass/catalog.py)가 함. GUI 와 같은 함수
   GET /api/timetable · POST /api/timetable {courses,holidays,base}. base 가 서버와 다르면 409 conflict */
"use strict";
const D=["mon","tue","wed","thu","fri","sat","sun"],K="월화수목금토일",PX=0.9;
let T=null,saved="",editing=-1;
const mins=t=>{const [h,m]=t.split(":");return h*60+ +m};
const snap=()=>JSON.stringify([T.courses,T.holidays]);
/* 항목 순서만 다른 것은 고친 것이 아님(창에서 확인만 누른 경우) */
const same=x=>JSON.stringify(x.map(rows=>rows.map(r=>Object.entries(r).sort((a,b)=>a[0]<b[0]?-1:1))));
const dirty=()=>T&&same([T.courses,T.holidays])!==same(JSON.parse(saved));
net.hold=()=>!!dirty()||$("#ed").open;          // 고친 것이 있거나 쓰는 중이면 접속이 끝나도 화면을 떠나지 않음
function clashes(){
  const out=[];
  D.forEach((d,i)=>{const c=T.courses.filter(x=>x.days.includes(d)).sort((a,b)=>mins(a.start)-mins(b.start));
    c.forEach((a,k)=>c.slice(k+1).forEach(b=>{if(mins(b.start)<mins(a.end))out.push({d,i,a,b})}))});
  return out;
}
/* 겹치는 수업은 나란히 */
function lanes(list){
  const pos=new Map();let group=[],end=-1;
  const flush=()=>{const n=Math.max(0,...group.map(c=>pos.get(c).l+1));group.forEach(c=>pos.get(c).n=n);group=[]};
  list.forEach(c=>{const s=mins(c.start);if(s>=end){flush();end=-1}
    const used=group.filter(g=>mins(g.end)>s).map(g=>pos.get(g).l);let l=0;while(used.includes(l))l++;
    pos.set(c,{l,n:1});group.push(c);end=Math.max(end,mins(c.end))});
  flush();return pos;
}
function draw(){
  const cl=clashes(),bad=new Set(cl.flatMap(x=>[x.d+T.courses.indexOf(x.a),x.d+T.courses.indexOf(x.b)]));
  $("#clash").hidden=!cl.length;
  $("#clash").firstElementChild.textContent=cl.length?"시간이 겹치는 수업: "+cl.slice(0,3).map(x=>`${K[x.i]}요일 ${x.a.name} · ${x.b.name}`).join(", ")+(cl.length>3?` 외 ${cl.length-3}건`:"")+". 녹화는 한 번에 하나만 됩니다.":"";
  $("#empty").hidden=!!T.courses.length;$("#grid").hidden=!T.courses.length;
  const all=T.courses.flatMap(c=>[mins(c.start),mins(c.end)]),h0=Math.min(9,Math.floor(Math.min(...all,540)/60)),h1=Math.max(18,Math.ceil(Math.max(...all,1080)/60));
  const n=T.courses.some(c=>c.days.includes("sun"))?7:T.courses.some(c=>c.days.includes("sat"))?6:5,today=(new Date().getDay()+6)%7,H=(h1-h0)*60*PX+16;
  const g=$("#grid");g.style.gridTemplateColumns=`var(--axis) repeat(${n},minmax(0,1fr))`;
  const kids=[el("div","dh")];
  for(let i=0;i<n;i++){const h=el("div","dh",K[i]+(i===today?" 오늘":""));if(i===today)h.dataset.today="";kids.push(h)}
  const ax=el("div","col");ax.style.height=H+"px";
  for(let h=h0;h<=h1;h++){const t=el("span","hh num",String(h).padStart(2,"0"));t.style.top=(h-h0)*60*PX+8+"px";ax.append(t)}
  kids.push(ax);
  const days=[];
  for(let i=0;i<7;i++){
    const list=T.courses.filter(c=>c.days.includes(D[i])).sort((a,b)=>mins(a.start)-mins(b.start)||mins(b.end)-mins(a.end));
    if(i<n){const col=el("div","col"),pos=lanes(list);
      for(let h=h0;h<=h1;h++){const r=el("div","hr");r.style.top=(h-h0)*60*PX+8+"px";col.append(r)}
      list.forEach(c=>{const k=T.courses.indexOf(c),b=el("button","cls"),p=pos.get(c);b.type="button";if(bad.has(D[i]+k))b.dataset.clash="";
        b.append(el("b","",c.name),el("span","num",`${c.start}~${c.end}`),el("span","",c.room?` ${c.room}`:""));
        b.style.cssText=`top:${(mins(c.start)-h0*60)*PX+8}px;height:${Math.max(24,(mins(c.end)-mins(c.start))*PX-2)}px;left:calc(${p.l/p.n*100}% + 2px);width:calc(${100/p.n}% - 4px);border-left-color:${c.color}`;
        b.addEventListener("click",()=>edit(k));col.append(b)});
      kids.push(col)}
    if(list.length){const box=el("div","day"),h=el("h3","",K[i]+"요일");if(i===today){const tg=el("span","tag","오늘");tg.dataset.tone="info";h.append(tg)}box.append(h);days.push(box);list.forEach(c=>{const k=T.courses.indexOf(c),b=el("button","lesson"),x=el("span");b.type="button";b.style.borderLeftColor=c.color;
      x.append(el("b","",c.name),el("small","",[c.room,c.professor].filter(Boolean).join(" · ")||"강의실 미정"));b.append(el("time","num",`${c.start}~${c.end}`),x);if(bad.has(D[i]+k)){const tg=el("span","tag","겹침");tg.dataset.tone="warn";b.append(tg)}b.addEventListener("click",()=>edit(k));box.append(b)})}
  }
  g.replaceChildren(...kids);$("#days").replaceChildren(...days);
  const nx=T.upcoming.map(u=>{const li=el("li"),d=new Date(u.start),gg=el("div","",u.name);if(u.skipped!==null)gg.append(el("small","",`휴일이라 건너뜀${u.skipped?`: ${u.skipped}`:""}`));
    li.append(el("time","",`${d.getMonth()+1}/${d.getDate()}(${K[(d.getDay()+6)%7]}) ${u.start.slice(11,16)}~${u.end.slice(11,16)}`),gg);return li});
  $("#next").replaceChildren(...(nx.length?nx:[el("li","empty","예정된 녹화가 없습니다.")]));
  const hs=T.holidays.map((h,i)=>{const li=el("li"),b=el("button","btn btn-danger","삭제");b.type="button";b.setAttribute("aria-label",`${h.day} ${h.name} 삭제`);b.addEventListener("click",()=>{T.holidays.splice(i,1);draw()});
    li.append(el("time","",h.day),el("div","",h.name||"이름 없음"),b);return li});
  $("#hols").replaceChildren(...(hs.length?hs:[el("li","empty","등록된 휴일이 없습니다.")]));
  $("#save").hidden=!dirty();
  if(dirty())status("저장 안 됨","warn");else status(`수업 ${T.courses.length}개`,"ok");
}
function take(d){T=d;saved=snap();$("#server").textContent=d.server||$("#server").textContent;if("approved" in d)showApproval(d.approved);lock(false);draw()}
function lock(v){$("#add").disabled=$("#addhol").disabled=v}
async function load(){const r=await call("/api/timetable");if(r.ok){msg("");take(r.data)}else{msg(failText(r),["다시 읽기",load]);status("읽지 못함","bad");lock(true)}}
const say=(id,t)=>{$(id).textContent=t;$(id).hidden=!t};
/* 창 열기. 폰에서는 첫 칸에 커서를 두지 않음(키보드가 올라와 창을 가림) */
function show(id,first){document.querySelectorAll(id+" [aria-invalid]").forEach(x=>x.removeAttribute("aria-invalid"));$(id).scrollTop=0;$(id).showModal();if(matchMedia("(pointer:fine)").matches)$(first).focus()}
function wrong(id,text,field){document.querySelectorAll(id+" [aria-invalid]").forEach(x=>x.removeAttribute("aria-invalid"));say(id+"-err",text);$(field).setAttribute("aria-invalid","true");$(field).focus()}
/* Enter 로 끝내기(한글 조합을 끝내는 Enter 는 빼고) */
for(const id of ["#ed","#hd"])$(id).addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.isComposing&&e.target.matches("input:not([type=checkbox]):not([type=radio])")){e.preventDefault();$(id+"-ok").click()}});
/* eClass 과목 펼침 목록: 수업명·과목코드 칸이 목록 하나를 같이 씀. 고르면 둘 다 채움. 목록에 없으면 그냥 적으면 됨 */
const LIST=$("#c-list"),FIELD={"c-name":"name","c-id":"course_id"};
let ask=0,wait=0,rows=[],at=-1,box=null;
const fold=()=>{LIST.hidden=true;rows=[];at=-1;if(box){box.setAttribute("aria-expanded","false");box.removeAttribute("aria-activedescendant")}box=null};
const COL={name:"name",id:"course_id",prof:"professor",room:"room",start:"start",end:"end"};
function choose(v){for(const k in COL)$("#c-"+k).value=v[COL[k]];document.querySelectorAll("#c-days input").forEach(x=>x.checked=v.days.includes(x.value));look()}
const now=()=>({...Object.fromEntries(Object.keys(COL).map(k=>[COL[k],$("#c-"+k).value])),days:[...document.querySelectorAll("#c-days :checked")].map(x=>x.value)});
function point(k){at=k;[...LIST.children].forEach((li,n)=>li.setAttribute("aria-selected",String(n===k)));const li=LIST.children[k];if(li){li.scrollIntoView({block:"nearest"});box.setAttribute("aria-activedescendant",li.id)}}
/* input 이 없으면 판정만 새로. list = name | course_id | all */
async function look(input,list=""){
  const n=++ask;clearTimeout(wait);if(!input)fold();
  const r=await call("/api/courses",{...now(),list});
  if(n!==ask||!$("#ed").open)return;
  const v=r.ok?r.data.verdict:{tone:"dim",text:"과목 목록을 읽지 못했습니다. 직접 적어도 됩니다."},j=$("#c-judge"),a=$("#c-apply");
  j.textContent=v.text;if(v.tone&&v.tone!=="dim")j.dataset.tone=v.tone;else delete j.dataset.tone;
  a.hidden=!v.apply;a.onclick=()=>choose(v.set);
  document.querySelectorAll(".combo-open").forEach(b=>b.hidden=!r.ok||!r.data.any);
  fold();if(!input||!r.ok||!r.data.items.length)return;
  rows=r.data.items;box=input;box.setAttribute("aria-expanded","true");
  LIST.replaceChildren(...rows.map((c,k)=>{const li=el("li"),x=el("span"),s=c.score===null?"":`일치 ${c.score}%`;li.id="c-opt"+k;li.setAttribute("role","option");
    x.append(el("b","",c.name),el("small","",[c.course_id||"코드 모름",c.term].filter(Boolean).join(" · ")));if(c.info)x.append(el("small","",c.info));li.append(x,el("small","num",s));li.addEventListener("click",()=>choose(c.set));return li}));
  input.closest(".combo").append(LIST);LIST.hidden=false;LIST.scrollTop=0;point(-1);LIST.scrollIntoView({block:"nearest"});
}
for(const id in FIELD){const i=$("#"+id);
  i.addEventListener("input",()=>{++ask;clearTimeout(wait);wait=setTimeout(()=>look(i,FIELD[id]),150)});
  i.addEventListener("keydown",e=>{if(e.isComposing)return;const open=box===i;
    if(e.key==="ArrowDown"||e.key==="ArrowUp"){e.preventDefault();if(open)point((at+(e.key==="ArrowDown"?1:rows.length+(at<0?0:-1)))%rows.length);else look(i,"all")}
    else if(open&&e.key==="Enter"&&at>=0){e.preventDefault();e.stopPropagation();choose(rows[at].set)}
    else if(open&&e.key==="Escape"){e.preventDefault();e.stopPropagation();fold()}
    else if(e.key==="Tab")fold()})}
document.querySelectorAll(".combo-open").forEach(b=>b.addEventListener("click",()=>{const i=$("#"+b.dataset.for);if(box===i)fold();else look(i,"all")}));
$("#ed").addEventListener("pointerdown",e=>{if(box&&!e.target.closest(".combo"))fold()});
$("#ed").addEventListener("cancel",e=>{if(box){e.preventDefault();fold()}});
$("#ed").addEventListener("close",()=>{++ask;clearTimeout(wait);fold()});
function edit(i){
  editing=i;const c=i<0?{name:"",days:[],start:"09:00",end:"10:30",room:"",professor:"",course_id:"",language:"",color:T.palette[T.courses.length%T.palette.length]}:T.courses[i];
  $("#ed-h").textContent=i<0?"수업 추가":"수업 수정";$("#ed-del").hidden=i<0;say("#ed-err","");
  const set={name:"name",start:"start",end:"end",room:"room",prof:"professor",id:"course_id",lang:"language"};
  for(const k in set)$("#c-"+k).value=c[set[k]];
  $("#c-days").replaceChildren(...D.map((d,k)=>{const l=el("label"),x=el("input");x.type="checkbox";x.value=d;x.checked=c.days.includes(d);x.setAttribute("aria-label",K[k]+"요일");l.append(x,el("span","",K[k]));return l}));
  const pal=T.palette.map(x=>x.toUpperCase()),cur=c.color.toUpperCase();if(!pal.includes(cur))pal.push(cur);
  $("#c-color").replaceChildren(...pal.map((p,k)=>{const l=el("label"),x=el("input"),s=el("span");x.type="radio";x.name="color";x.value=p===cur?c.color:p;x.checked=p===cur;x.setAttribute("aria-label",`색 ${k+1}`);s.style.background=p;l.append(x,s);return l}));
  $("#c-judge").textContent="";$("#c-apply").hidden=true;show("#ed","#c-name");look();
}
$("#ed-ok").addEventListener("click",()=>{
  const v=k=>$("#c-"+k).value.trim(),days=[...document.querySelectorAll("#c-days :checked")].map(x=>x.value);
  const bad=!v("name")?["수업명을 입력하세요.","#c-name"]:!days.length?["요일을 하나 이상 고르세요.","#c-days input"]:!v("start")||!v("end")?["시작과 종료 시각을 입력하세요.","#c-start"]:mins(v("end"))<=mins(v("start"))?["종료 시각이 시작보다 늦어야 합니다.","#c-end"]:null;
  if(bad){wrong("#ed",bad[0],bad[1]);return}
  const c={name:v("name"),days,start:v("start"),end:v("end"),professor:v("prof"),room:v("room"),color:$("#c-color :checked").value,language:v("lang"),course_id:v("id")};
  if(editing<0)T.courses.push(c);else T.courses[editing]=c;$("#ed").close();draw();
});
$("#ed-del").addEventListener("click",()=>{T.courses.splice(editing,1);$("#ed").close();draw()});
$("#ed-no").addEventListener("click",()=>$("#ed").close());
$("#add").addEventListener("click",()=>T&&edit(-1));
$("#addhol").addEventListener("click",()=>{if(!T)return;const n=new Date();      // 오늘로 채움: iPhone 은 빈 칸에도 오늘을 보여 줘서 고른 것으로 보임
  $("#h-day").value=[n.getFullYear(),n.getMonth()+1,n.getDate()].map(x=>String(x).padStart(2,"0")).join("-");$("#h-name").value="";say("#hd-err","");show("#hd","#h-day")});
$("#hd-no").addEventListener("click",()=>$("#hd").close());
$("#hd-ok").addEventListener("click",()=>{const day=$("#h-day").value;
  if(!day)return wrong("#hd","날짜를 고르세요.","#h-day");if(T.holidays.some(h=>h.day===day))return wrong("#hd","이미 등록된 날짜입니다.","#h-day");
  T.holidays.push({day,name:$("#h-name").value.trim()});T.holidays.sort((a,b)=>a.day<b.day?-1:1);$("#hd").close();draw()});
$("#undo").addEventListener("click",()=>{[T.courses,T.holidays]=JSON.parse(saved);draw()});
$("#dosave").addEventListener("click",async()=>{
  const b=$("#dosave");b.disabled=true;b.textContent="저장 중…";msg("");
  const r=await guarded("/api/timetable",{courses:T.courses,holidays:T.holidays,base:T.base},"시간표를 저장합니다. 자동 녹화가 이 시간표를 따릅니다.");
  b.disabled=false;b.textContent="저장";
  if(!r)return;
  if(r.ok)take(r.data);
  else{if(r.error==="conflict")msg("그사이 다른 곳에서 시간표가 바뀌어 저장하지 않았습니다. 최신 시간표를 불러오면 여기서 고친 내용은 사라집니다.",["최신 시간표 불러오기",load]);else msg(failText(r));scrollTo({top:0})}
});
addEventListener("beforeunload",e=>{if(dirty())e.preventDefault()});
load();

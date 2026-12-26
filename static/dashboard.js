const $=id=>document.getElementById(id);let enrollStream=null,enrollDetector=null,enrollFrame=null,enrollBusy=false,enrollAlignedSince=null,enrollWaitForClear=false,enrollClearSince=null,enrollGuideReady=false,enrollManualFallback=false,enrollStopped=false;
async function postJSON(url,data){const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});const d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d}
async function startCam(videoId,facing="user"){const v=$(videoId);const s=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:facing}},audio:false});v.srcObject=s;await v.play();return v}
function snap(v){if(!v||!v.videoWidth)throw Error("Enable camera and wait until video appears.");const c=document.createElement("canvas");c.width=v.videoWidth;c.height=v.videoHeight;c.getContext("2d").drawImage(v,0,0);return new Promise(resolve=>c.toBlob(resolve,"image/jpeg",.9))}
function applyOrgLogo(url){document.documentElement.style.setProperty("--org-bg-image",url?'url("'+url.replace(/["\\\\]/g,"")+'")':"none");const preview=$("brandPreview");if(preview){preview.style.backgroundImage=url?'url("'+url.replace(/["\\\\]/g,"")+'")':"none";preview.classList.toggle("has-logo",!!url);preview.innerHTML=url?"":"<span>LOGO PREVIEW</span>";}}
function showDashboard(org){$("auth").hidden=true;$("dashboard").hidden=false;$("orgTitle").textContent=org.name;$("orgCode").textContent=org.code;$("orgBadge").textContent=org.name;const kioskLink=$("openKiosk");if(kioskLink&&org.code)kioskLink.href="/attendance?org="+encodeURIComponent(org.code);applyOrgLogo(org.logo_url);loadReport();loadPayments()}
async function refreshSession(){try{const r=await fetch("/api/admin/me");if(r.ok){const d=await r.json();showDashboard(d.organization)}}catch(e){}}
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{document.querySelectorAll("[data-tab]").forEach(x=>x.classList.toggle("active",x===b));$("signupPane").hidden=b.dataset.tab!=="signup";$("loginPane").hidden=b.dataset.tab!=="login";$("authMsg").textContent=""});
$("signup").onclick=async()=>{try{const d=await postJSON("/api/org/signup",{org_name:$("orgName").value,email:$("newEmail").value,password:$("newPassword").value});$("authMsg").textContent="Organization created. Save your organization code.";showDashboard({name:$("orgName").value,code:d.organization_code})}catch(e){$("authMsg").textContent=e.message}};
$("login").onclick=async()=>{try{await postJSON("/api/admin/login",{email:$("loginEmail").value,password:$("loginPassword").value});await refreshSession()}catch(e){$("authMsg").textContent=e.message}};
$("logout").onclick=async()=>{await postJSON("/api/admin/logout",{});location.reload()};
async function submitEnrollment(manual=false){
 if(enrollBusy||enrollStopped)return;
 const name=$("memberName").value.trim(),code=$("memberCode").value.trim();
 if(!name||!code){$("enrollMsg").textContent="Enter the member's full name and ID before scanning.";return;}
 if(!enrollStream){$("enrollMsg").textContent="Enable camera first.";return;}
 enrollBusy=true;
 const frame=$("enrollVideo").closest(".camera-frame"),guide=$("enrollGuideText");
 frame.classList.remove("face-aligned","face-bad","face-good");frame.classList.add("face-checking");
 if(guide)guide.textContent="SERVER CHECKING LIVE FACE…";
 $("enrollMsg").textContent="Verifying the live face on the server. Please keep still.";
 try{
  const f=new FormData();f.append("full_name",name);f.append("member_code",code);f.append("face",await snap($("enrollVideo")),"member-face.jpg");
  const r=await fetch("/api/admin/members",{method:"POST",body:f});const d=await r.json();
  if(d.liveness_passed===true){frame.classList.remove("face-checking","face-aligned","face-bad");frame.classList.add("face-good");if(guide)guide.textContent="LIVE FACE VERIFIED · MEMBER ENROLLED";}
  if(d.status==="liveness_failed"){frame.classList.remove("face-checking","face-good");frame.classList.add("face-bad");if(guide)guide.textContent="LIVENESS FAILED · NOT ENROLLED";throw Error(d.error||"Live-face verification failed.");}
  if(d.status==="liveness_unavailable"){frame.classList.remove("face-checking","face-good");frame.classList.add("face-bad");if(guide)guide.textContent="LIVENESS CHECK UNAVAILABLE";throw Error(d.error||"Liveness verification unavailable. Member was not enrolled.");}
  if(!r.ok)throw Error(d.error||"Member enrollment failed.");
  $("enrollMsg").textContent=d.message+" Member ID: "+d.member_id;
  enrollStopped=true;enrollWaitForClear=false;enrollAlignedSince=null;loadReport();
 }catch(e){
  $("enrollMsg").textContent=e.message;
  if(!enrollStopped){enrollWaitForClear=true;enrollClearSince=null;enrollAlignedSince=null;}
 }finally{enrollBusy=false;}
}
async function startEnrollGuide(video){
 stopEnrollGuide();
 const frame=video.closest(".camera-frame"),guide=$("enrollGuideText");
 frame.classList.remove("face-good","face-bad","face-aligned","face-checking");
 guide.textContent="LOADING FACE POSITION GUIDE";
 try{
  if(!enrollDetector){
   const vision=await import("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/+esm");
   const fileset=await vision.FilesetResolver.forVisionTasks("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm");
   enrollDetector=await vision.FaceDetector.createFromOptions(fileset,{baseOptions:{modelAssetPath:"https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite"},runningMode:"VIDEO",minDetectionConfidence:.55});
  }
  enrollGuideReady=true;guide.textContent="ONE PERSON · CENTER YOUR FACE";
  const tick=now=>{
   if(!video.srcObject||video.paused||video.readyState<2||enrollStopped)return;
   try{
    const faces=enrollDetector.detectForVideo(video,now).detections||[];
    let good=false;
    if(faces.length===1){
     const b=faces[0].boundingBox,w=video.videoWidth,h=video.videoHeight;
     const cx=(b.originX+b.width/2)/w,cy=(b.originY+b.height/2)/h,fw=b.width/w,fh=b.height/h;
     good=cx>=.36&&cx<=.64&&cy>=.30&&cy<=.70&&fw>=.16&&fw<=.48&&fh>=.25&&fh<=.76;
    }
    if(enrollWaitForClear){
     if(faces.length===0){if(enrollClearSince===null)enrollClearSince=now;if(now-enrollClearSince>=700){enrollWaitForClear=false;enrollClearSince=null;guide.textContent="ONE PERSON · CENTER YOUR FACE";}}
     else enrollClearSince=null;
    }
    if(!enrollWaitForClear){
     if(good){
      frame.classList.remove("face-bad");frame.classList.add("face-aligned");
      guide.textContent="POSITION GOOD · HOLD STILL";
      if(enrollAlignedSince===null)enrollAlignedSince=now;
      if(now-enrollAlignedSince>=650&&!enrollBusy)submitEnrollment();
     }else{
      enrollAlignedSince=null;frame.classList.remove("face-aligned","face-checking");frame.classList.add("face-bad");
      guide.textContent=faces.length>1?"ONLY ONE FACE IN FRAME":faces.length===0?"NO FACE DETECTED · MOVE INTO FRAME":"ADJUST FACE · CENTER AND MOVE CLOSER";
     }
    }else{enrollAlignedSince=null;guide.textContent=faces.length?"STEP AWAY FOR A MOMENT":"READY FOR NEXT ATTEMPT";}
   }catch(e){enrollGuideReady=false;frame.classList.remove("face-aligned","face-checking");frame.classList.add("face-bad");guide.textContent="FACE POSITION CHECK UNAVAILABLE";$("enrollMsg").textContent="Face guide failed. You can use manual capture; server liveness verification will still be required.";enrollManualFallback=true;}
   enrollFrame=requestAnimationFrame(tick);
  };
  enrollFrame=requestAnimationFrame(tick);
 }catch(e){
  enrollGuideReady=false;enrollManualFallback=true;frame.classList.remove("face-aligned","face-checking");frame.classList.add("face-bad");
  guide.textContent="FACE GUIDE UNAVAILABLE · MANUAL CAPTURE AVAILABLE";
  $("enrollMsg").textContent="Face-position guide could not load. Use manual capture; server-side liveness verification will still run.";
 }
}
function stopEnrollGuide(){if(enrollFrame)cancelAnimationFrame(enrollFrame);enrollFrame=null;}
$("enrollCamera").onclick=async()=>{try{if(!navigator.mediaDevices?.getUserMedia)throw Error("Camera is unavailable. Open this page over HTTPS and allow camera access.");enrollStream=await startCam("enrollVideo");enrollStopped=false;enrollWaitForClear=false;enrollClearSince=null;enrollAlignedSince=null;$("enrollMsg").textContent="Camera ready. Center one face in the guide; enrollment will start automatically.";startEnrollGuide(enrollStream)}catch(e){$("enrollMsg").textContent=e.name==="NotAllowedError"?"Camera permission denied. Allow camera access in browser settings and reload.":e.name==="NotFoundError"?"No camera found on this device.":e.message}};
$("enroll").onclick=()=>submitEnrollment(true);
function fmtHours(seconds){const mins=Math.floor((seconds||0)/60);return Math.floor(mins/60)+"h "+String(mins%60).padStart(2,"0")+"m"}
let calendarMonth=new Date();calendarMonth=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth(),1);
let calendarDays=[];
function dateKey(y,m,d){return y+"-"+String(m+1).padStart(2,"0")+"-"+String(d).padStart(2,"0")}
function renderCalendar(days,employees){
 const year=calendarMonth.getFullYear(),month=calendarMonth.getMonth();
 $("calendarMonth").textContent=calendarMonth.toLocaleDateString("en-IN",{month:"long",year:"numeric"});
 const byDate={};days.forEach(day=>(byDate[day.date]??=[]).push(day));
 const selected=$("workEmployee").value;
 const activeDays=days.filter(x=>x.status==="complete");
 const workedDayCount=days.filter(x=>x.check_in).length;
 const totalSeconds=activeDays.reduce((n,x)=>n+(x.worked_seconds||0),0);
 $("metricDays").textContent=workedDayCount;
 $("metricHours").textContent=fmtHours(totalSeconds);
 $("metricIncomplete").textContent=days.filter(x=>x.status!=="complete").length;
 const root=$("attendanceCalendar");root.replaceChildren();
 const weekdays=["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
 weekdays.forEach(name=>{const el=document.createElement("div");el.className="calendar-weekday";el.textContent=name;root.append(el)});
 const first=new Date(year,month,1).getDay(),count=new Date(year,month+1,0).getDate();
 for(let i=0;i<first;i++){const blank=document.createElement("div");blank.className="calendar-cell calendar-empty";root.append(blank)}
 for(let day=1;day<=count;day++){
  const key=dateKey(year,month,day),items=byDate[key]||[];
  const cell=document.createElement("button");cell.type="button";cell.className="calendar-cell";
  const today=new Date();if(key===dateKey(today.getFullYear(),today.getMonth(),today.getDate()))cell.classList.add("is-today");
  if(items.some(x=>x.status==="incomplete"))cell.classList.add("has-incomplete");
  else if(items.some(x=>x.status==="complete"))cell.classList.add("has-complete");
  const num=document.createElement("b");num.className="calendar-date";num.textContent=day;cell.append(num);
  if(items.length){
   const names=document.createElement("span");names.className="calendar-count";names.textContent=items.length===1?items[0].full_name:items.length+" employees";cell.append(names);
   items.slice(0,2).forEach(item=>{const line=document.createElement("small");line.className="calendar-event";line.textContent=(item.check_in||"—")+" → "+(item.check_out||"—");cell.append(line)});
   if(items.length>2){const more=document.createElement("small");more.className="calendar-more";more.textContent="+"+(items.length-2)+" more";cell.append(more)}
   const hrs=items.reduce((n,x)=>n+(x.worked_seconds||0),0);if(hrs){const total=document.createElement("small");total.className="calendar-total";total.textContent=fmtHours(hrs);cell.append(total)}
  }else{const empty=document.createElement("small");empty.className="calendar-no-record";empty.textContent="—";cell.append(empty)}
  cell.onclick=()=>showCalendarDay(key,items);
  root.append(cell);
 }
 const trailing=(7-((first+count)%7))%7;for(let i=0;i<trailing;i++){const blank=document.createElement("div");blank.className="calendar-cell calendar-empty";root.append(blank)}
}
function showCalendarDay(key,items){
 const panel=$("calendarDayDetail");panel.replaceChildren();
 const heading=document.createElement("h4");heading.textContent=new Date(key+"T12:00:00").toLocaleDateString("en-IN",{weekday:"long",day:"numeric",month:"long",year:"numeric"});panel.append(heading);
 if(!items.length){const p=document.createElement("p");p.textContent="No attendance recorded on this date.";panel.append(p);return}
 items.forEach(item=>{
  const row=document.createElement("div");row.className="calendar-detail-row";
  const name=document.createElement("strong");name.textContent=item.full_name+" · "+item.member_code;
  const times=document.createElement("span");times.textContent="In: "+(item.check_in||"Not recorded")+"  |  Out: "+(item.check_out||"Not recorded");
  const hours=document.createElement("span");hours.textContent=item.status==="complete"?"Worked: "+fmtHours(item.worked_seconds):"Incomplete attendance — hours not included in total";
  row.append(name,times,hours);
  [["Check-in photo",item.check_in_event],["Check-out photo",item.check_out_event]].forEach(([label,event])=>{
   if(!event||!event.photo_url)return;
   const proof=document.createElement("div");proof.className="attendance-proof";
   const caption=document.createElement("small");caption.textContent=label;
   const img=document.createElement("img");img.src=event.photo_url;img.alt=label+" for "+item.full_name;img.loading="lazy";
   proof.append(caption,img);row.append(proof);
  });
  panel.append(row);
 });
}
async function loadReport(){
 try{
  const year=calendarMonth.getFullYear(),month=calendarMonth.getMonth();
  const params=new URLSearchParams({start_date:dateKey(year,month,1),end_date:dateKey(year,month,new Date(year,month+1,0).getDate())});
  if($("workEmployee").value)params.set("person_id",$("workEmployee").value);
  const r=await fetch("/api/admin/work-hours?"+params.toString());const d=await r.json();
  if(!r.ok)throw Error(d.error||"Could not load attendance calendar.");
  $("memberCount").textContent=d.employees.length+" employees";
  const select=$("workEmployee"),chosen=select.value;
  if(!chosen||!Array.from(select.options).some(o=>o.value===chosen)){
   select.innerHTML='<option value="">All employees</option>';
   d.employees.forEach(p=>{const o=document.createElement("option");o.value=p.person_id;o.textContent=p.full_name+" · "+p.member_code;select.append(o)});
   select.value=chosen&&Array.from(select.options).some(o=>o.value===chosen)?chosen:"";
  }
  calendarDays=d.days;renderCalendar(d.days,d.employees);
  $("workReportMsg").textContent=d.days.some(x=>x.status!=="complete")?"Incomplete days are highlighted. Only days with both check-in and check-out count toward total hours.":"Attendance calendar updated.";
 }catch(e){$("workReportMsg").textContent=e.message}
}
$("refresh").onclick=loadReport;
$("workEmployee").onchange=loadReport;
$("prevMonth").onclick=()=>{calendarMonth=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth()-1,1);loadReport()};
$("nextMonth").onclick=()=>{calendarMonth=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth()+1,1);loadReport()};
$("todayMonth").onclick=()=>{const n=new Date();calendarMonth=new Date(n.getFullYear(),n.getMonth(),1);loadReport()};
async function loadPayments(){
 const msg=$("paymentMsg");
 try{
  const r=await fetch("/api/admin/payments");const d=await r.json();
  if(!r.ok)throw Error(d.error||"Could not load payments.");
  $("paymentCollected").textContent=money(d.totals.paid_paise);
  $("paymentRemaining").textContent=money(d.totals.balance_paise);
  $("paymentPaidCount").textContent=d.totals.paid_members;
  $("paymentPendingCount").textContent=d.totals.pending_members;
  const body=$("paymentRows");body.replaceChildren();
  d.members.forEach(m=>{
   const tr=document.createElement("tr");
   const worker=document.createElement("td");const person=document.createElement("div");person.className="payment-person";
   const img=document.createElement("img");img.src=m.photo_url;img.alt="";img.loading="lazy";
   const nm=document.createElement("span");nm.textContent=m.full_name+" · "+m.member_code;person.append(img,nm);worker.append(person);
   const fee=document.createElement("td");fee.textContent=money(m.fee_paise);
   const paid=document.createElement("td");paid.textContent=money(m.paid_paise);
   const balance=document.createElement("td");balance.textContent=money(m.balance_paise);
   const status=document.createElement("td");status.textContent=m.status;
   const actions=document.createElement("td");
   const feeBtn=document.createElement("button");feeBtn.className="soft";feeBtn.textContent="Set fee";
   feeBtn.onclick=async()=>{const value=prompt("Set total fee in ₹ for "+m.full_name,m.fee_paise?String((m.fee_paise/100).toFixed(2)):"");if(value===null)return;try{const res=await fetch("/api/admin/members/"+encodeURIComponent(m.id)+"/fee",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({fee:value})});const data=await res.json();if(!res.ok)throw Error(data.error);msg.textContent=data.message;loadPayments()}catch(e){msg.textContent=e.message}};
   actions.append(feeBtn);
   if(m.balance_paise>0&&m.fee_paise>0){
    const payBtn=document.createElement("button");payBtn.className="soft";payBtn.textContent="Record payment";
    payBtn.onclick=async()=>{const value=prompt("Amount received in ₹ (remaining "+money(m.balance_paise)+")");if(value===null)return;const method=prompt("Method: Cash, UPI, Bank transfer, Card, Other","UPI");if(method===null)return;try{const res=await fetch("/api/admin/members/"+encodeURIComponent(m.id)+"/payments",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({amount:value,method:method.trim()})});const data=await res.json();if(!res.ok)throw Error(data.error);msg.textContent=data.message;loadPayments()}catch(e){msg.textContent=e.message}};
    actions.append(payBtn);
   }
   tr.append(worker,fee,paid,balance,status,actions);body.append(tr);
  });
  const hist=$("paymentHistory");hist.replaceChildren();
  d.history.forEach(p=>{const tr=document.createElement("tr");[p.full_name+" · "+p.member_code,money(p.amount_paise),p.method,new Date(p.paid_at).toLocaleString("en-IN"),p.note||"—"].forEach(v=>{const td=document.createElement("td");td.textContent=v;tr.append(td)});hist.append(tr)});
  msg.textContent="Payment records updated.";
 }catch(e){msg.textContent=e.message}
}
function money(paise){return new Intl.NumberFormat("en-IN",{style:"currency",currency:"INR",maximumFractionDigits:2}).format((paise||0)/100)}
$("refreshPayments").onclick=loadPayments;
refreshSession();
$("saveLogo").onclick=async()=>{try{const file=$("orgLogo").files[0];if(!file)throw Error("Choose a logo image first.");if(file.size>3*1024*1024)throw Error("Logo must be smaller than 3 MB.");const form=new FormData();form.append("logo",file);const r=await fetch("/api/admin/branding/logo",{method:"POST",body:form});const d=await r.json();if(!r.ok)throw Error(d.error||"Could not save logo.");applyOrgLogo(d.logo_url);$("brandingMsg").textContent=d.message;$("orgLogo").value=""}catch(e){$("brandingMsg").textContent=e.message}};
$("removeLogo").onclick=async()=>{try{const r=await fetch("/api/admin/branding/logo",{method:"DELETE"});const d=await r.json();if(!r.ok)throw Error(d.error||"Could not remove logo.");applyOrgLogo(null);$("brandingMsg").textContent=d.message;$("orgLogo").value=""}catch(e){$("brandingMsg").textContent=e.message}};
$("orgLogo").onchange=()=>{const file=$("orgLogo").files[0];if(!file)return;const url=URL.createObjectURL(file);const preview=$("brandPreview");preview.style.backgroundImage='url("'+url+'")';preview.classList.add("has-logo");preview.innerHTML="";};

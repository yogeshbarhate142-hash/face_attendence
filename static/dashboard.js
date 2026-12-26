const $=id=>document.getElementById(id);let enrollStream=null;
async function postJSON(url,data){const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});const d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d}
async function startCam(videoId,facing="user"){const v=$(videoId);const s=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:facing}},audio:false});v.srcObject=s;await v.play();return v}
function snap(v){if(!v||!v.videoWidth)throw Error("Enable camera and wait until video appears.");const c=document.createElement("canvas");c.width=v.videoWidth;c.height=v.videoHeight;c.getContext("2d").drawImage(v,0,0);return new Promise(resolve=>c.toBlob(resolve,"image/jpeg",.9))}
function applyOrgLogo(url){document.documentElement.style.setProperty("--org-bg-image",url?'url("'+url.replace(/["\\\\]/g,"")+'")':"none");const preview=$("brandPreview");if(preview){preview.style.backgroundImage=url?'url("'+url.replace(/["\\\\]/g,"")+'")':"none";preview.classList.toggle("has-logo",!!url);preview.innerHTML=url?"":"<span>LOGO PREVIEW</span>";}}
function showDashboard(org){$("auth").hidden=true;$("dashboard").hidden=false;$("orgTitle").textContent=org.name;$("orgCode").textContent=org.code;$("orgBadge").textContent=org.name;applyOrgLogo(org.logo_url);loadReport()}
async function refreshSession(){try{const r=await fetch("/api/admin/me");if(r.ok){const d=await r.json();showDashboard(d.organization)}}catch(e){}}
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{document.querySelectorAll("[data-tab]").forEach(x=>x.classList.toggle("active",x===b));$("signupPane").hidden=b.dataset.tab!=="signup";$("loginPane").hidden=b.dataset.tab!=="login";$("authMsg").textContent=""});
$("signup").onclick=async()=>{try{const d=await postJSON("/api/org/signup",{org_name:$("orgName").value,email:$("newEmail").value,password:$("newPassword").value});$("authMsg").textContent="Organization created. Save your organization code.";showDashboard({name:$("orgName").value,code:d.organization_code})}catch(e){$("authMsg").textContent=e.message}};
$("login").onclick=async()=>{try{await postJSON("/api/admin/login",{email:$("loginEmail").value,password:$("loginPassword").value});await refreshSession()}catch(e){$("authMsg").textContent=e.message}};
$("logout").onclick=async()=>{await postJSON("/api/admin/logout",{});location.reload()};
$("enrollCamera").onclick=async()=>{try{enrollStream=await startCam("enrollVideo");$("enrollMsg").textContent="Camera ready."}catch(e){$("enrollMsg").textContent=e.message}};
$("enroll").onclick=async()=>{try{if(!enrollStream)throw Error("Enable camera first.");const f=new FormData();f.append("full_name",$("memberName").value);f.append("member_code",$("memberCode").value);f.append("face",await snap($("enrollVideo")),"face.jpg");const r=await fetch("/api/admin/members",{method:"POST",body:f});const d=await r.json();if(!r.ok)throw Error(d.error);$("enrollMsg").textContent=d.message+" Member ID: "+d.member_id;loadReport()}catch(e){$("enrollMsg").textContent=e.message}};
function fmtHours(seconds){const mins=Math.floor((seconds||0)/60);return Math.floor(mins/60)+"h "+String(mins%60).padStart(2,"0")+"m"}
function cell(row,value){const td=document.createElement("td");td.textContent=value??"—";row.append(td);return td}
async function loadReport(){
 try{
  const params=new URLSearchParams();
  if($("workStart").value)params.set("start_date",$("workStart").value);
  if($("workEnd").value)params.set("end_date",$("workEnd").value);
  if($("workEmployee").value)params.set("person_id",$("workEmployee").value);
  const r=await fetch("/api/admin/work-hours?"+params.toString());
  const d=await r.json();if(!r.ok)throw Error(d.error||"Could not load work-hours report.");
  $("memberCount").textContent=d.employees.length+" employees in this view";
  const select=$("workEmployee"), chosen=select.value;
  const options=d.employees.map(p=>({id:p.person_id,name:p.full_name+" · "+p.member_code}));
  if(!chosen||!options.some(p=>p.id===chosen)){
   select.innerHTML='<option value="">All employees</option>';
   options.forEach(p=>{const o=document.createElement("option");o.value=p.id;o.textContent=p.name;select.append(o)});
   select.value=chosen&&options.some(p=>p.id===chosen)?chosen:"";
  }
  const summary=$("workSummary");summary.replaceChildren();
  if(!d.employees.length){const tr=document.createElement("tr");cell(tr,"No employees found for this selection.").colSpan=5;summary.append(tr)}
  d.employees.forEach(p=>{const tr=document.createElement("tr");cell(tr,p.full_name+" · "+p.member_code);cell(tr,p.days_worked);cell(tr,p.completed_days);cell(tr,fmtHours(p.total_seconds));cell(tr,p.incomplete_days);summary.append(tr)});
  const days=$("workDays");days.replaceChildren();
  if(!d.days.length){const tr=document.createElement("tr");cell(tr,"No attendance records in this date range.").colSpan=6;days.append(tr)}
  d.days.forEach(p=>{const tr=document.createElement("tr");cell(tr,p.date);cell(tr,p.full_name+" · "+p.member_code);cell(tr,p.check_in);cell(tr,p.check_out);cell(tr,p.status==="complete"?fmtHours(p.worked_seconds):"—");cell(tr,p.status==="complete"?"Complete":p.status==="incomplete"?"Incomplete":"No check-in");days.append(tr)});
  $("workReportMsg").textContent=d.days.some(x=>x.status==="incomplete")?"Incomplete days are excluded from total hours until both check-in and check-out exist.":"All displayed attendance days are paired.";
 }catch(e){$("workReportMsg").textContent=e.message}
}
$("refresh").onclick=loadReport;
$("applyWorkFilters").onclick=loadReport;
$("workEmployee").onchange=loadReport;
(function initWorkDates(){const now=new Date();const localDate=d=>{const x=new Date(d.getTime()-d.getTimezoneOffset()*60000);return x.toISOString().slice(0,10)};$("workStart").value=localDate(new Date(now.getFullYear(),now.getMonth(),1));$("workEnd").value=localDate(now)})();
refreshSession();
$("saveLogo").onclick=async()=>{try{const file=$("orgLogo").files[0];if(!file)throw Error("Choose a logo image first.");if(file.size>3*1024*1024)throw Error("Logo must be smaller than 3 MB.");const form=new FormData();form.append("logo",file);const r=await fetch("/api/admin/branding/logo",{method:"POST",body:form});const d=await r.json();if(!r.ok)throw Error(d.error||"Could not save logo.");applyOrgLogo(d.logo_url);$("brandingMsg").textContent=d.message;$("orgLogo").value=""}catch(e){$("brandingMsg").textContent=e.message}};
$("removeLogo").onclick=async()=>{try{const r=await fetch("/api/admin/branding/logo",{method:"DELETE"});const d=await r.json();if(!r.ok)throw Error(d.error||"Could not remove logo.");applyOrgLogo(null);$("brandingMsg").textContent=d.message;$("orgLogo").value=""}catch(e){$("brandingMsg").textContent=e.message}};
$("orgLogo").onchange=()=>{const file=$("orgLogo").files[0];if(!file)return;const url=URL.createObjectURL(file);const preview=$("brandPreview");preview.style.backgroundImage='url("'+url+'")';preview.classList.add("has-logo");preview.innerHTML="";};

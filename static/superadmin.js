const $=id=>document.getElementById(id);
async function requestJSON(url,options={}){const r=await fetch(url,{...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});const d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d}
function showOwner(){ $("superAuth").hidden=true;$("superDashboard").hidden=false;loadStats() }
async function loadStats(){
 $("superDataMsg").textContent="Refreshing platform statistics…";
 try{
  const d=await requestJSON("/api/superadmin/stats");
  $("totalOrgs").textContent=Number(d.totals.organizations).toLocaleString("en-IN");
  $("totalMembers").textContent=Number(d.totals.members).toLocaleString("en-IN");
  $("totalAttendance").textContent=Number(d.totals.attendance_records).toLocaleString("en-IN");
  $("newOrgs").textContent=Number(d.totals.new_this_month).toLocaleString("en-IN");
  const body=$("orgRows");body.replaceChildren();
  if(!d.organizations.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=5;td.textContent="No organisations registered yet.";tr.append(td);body.append(tr)}
  d.organizations.forEach(org=>{
   const tr=document.createElement("tr");
   const values=[org.name,new Date(org.created_at).toLocaleDateString("en-IN"),Number(org.member_count).toLocaleString("en-IN"),Number(org.attendance_count).toLocaleString("en-IN"),org.last_activity?new Date(org.last_activity).toLocaleString("en-IN"):"No activity yet"];
   values.forEach(value=>{const td=document.createElement("td");td.textContent=value;tr.append(td)});
   body.append(tr);
  });
  $("superDataMsg").textContent="Updated "+new Date(d.generated_at).toLocaleString("en-IN")+" · India time"+(d.organizations.length>=d.organizations_limit?" · Showing latest 100 organisations":"");
 }catch(e){$("superDataMsg").textContent=e.message;if(e.message.includes("sign-in")){ $("superDashboard").hidden=true;$("superAuth").hidden=false }}
}
$("superLogin").onclick=async()=>{
 $("superAuthMsg").textContent="Signing in…";
 try{await requestJSON("/api/superadmin/login",{method:"POST",body:JSON.stringify({email:$("superEmail").value,password:$("superPassword").value})});$("superPassword").value="";showOwner()}
 catch(e){$("superAuthMsg").textContent=e.message}
};
$("superPassword").addEventListener("keydown",e=>{if(e.key==="Enter")$("superLogin").click()});
$("superRefresh").onclick=loadStats;
$("superLogout").onclick=async()=>{try{await requestJSON("/api/superadmin/logout",{method:"POST",body:"{}"})}finally{location.reload()}};
requestJSON("/api/superadmin/stats").then(showOwner).catch(()=>{});

const $=id=>document.getElementById(id);
async function requestJSON(url,options={}){const r=await fetch(url,{...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});const d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d}
function showOwner(){$("superAuth").hidden=true;$("superDashboard").hidden=false;loadStats()}
function cell(row,value){const td=document.createElement("td");td.textContent=value??"—";row.append(td);return td}
function actionButton(label,className,onClick){const b=document.createElement("button");b.type="button";b.className=className;b.textContent=label;b.addEventListener("click",onClick);return b}
async function loadStats(){
 $("superDataMsg").textContent="Refreshing platform statistics…";
 try{
  const d=await requestJSON("/api/superadmin/stats");
  $("totalOrgs").textContent=Number(d.totals.organizations).toLocaleString("en-IN");
  $("totalMembers").textContent=Number(d.totals.members).toLocaleString("en-IN");
  $("totalAttendance").textContent=Number(d.totals.attendance_records).toLocaleString("en-IN");
  $("newOrgs").textContent=Number(d.totals.new_this_month).toLocaleString("en-IN");
  const body=$("orgRows");body.replaceChildren();
  if(!d.organizations.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=8;td.textContent="No organisations registered yet.";tr.append(td);body.append(tr)}
  d.organizations.forEach(org=>{
   const tr=document.createElement("tr");cell(tr,org.name);cell(tr,org.code);
   const mailCell=cell(tr,org.admin_email||"No admin email");
   if(org.admin_email){const mail=document.createElement("a");mail.href="mailto:"+org.admin_email;mail.textContent=org.admin_email;mail.className="owner-mail";mailCell.replaceChildren(mail)}
   cell(tr,new Date(org.created_at).toLocaleDateString("en-IN"));
   cell(tr,Number(org.member_count).toLocaleString("en-IN"));cell(tr,Number(org.attendance_count).toLocaleString("en-IN"));
   cell(tr,org.last_activity?new Date(org.last_activity).toLocaleString("en-IN"):"No activity yet");
   const actions=cell(tr,"");actions.className="owner-actions";
   actions.append(actionButton("View details","soft owner-view",()=>loadOrganization(org.id)));
   actions.append(actionButton("Remove","owner-delete",()=>deleteOrganization(org)));
   body.append(tr);
  });
  $("superDataMsg").textContent="Updated "+new Date(d.generated_at).toLocaleString("en-IN")+" · India time"+(d.organizations.length>=d.organizations_limit?" · Showing latest 100 organisations":"");
 }catch(e){$("superDataMsg").textContent=e.message;if(e.message.toLowerCase().includes("sign-in")){$("superDashboard").hidden=true;$("superAuth").hidden=false}}
}
async function loadOrganization(orgId){
 const panel=$("orgDetail");panel.hidden=false;panel.textContent="Loading organisation details…";
 try{
  const d=await requestJSON("/api/superadmin/organizations/"+encodeURIComponent(orgId)),org=d.organization;panel.replaceChildren();
  const heading=document.createElement("div");heading.className="org-detail-heading";
  const title=document.createElement("div"),h=document.createElement("h3"),meta=document.createElement("p");h.textContent=org.name;meta.className="super-muted";meta.textContent="Organisation code: "+org.code+" · Registered: "+new Date(org.created_at).toLocaleString("en-IN");title.append(h,meta);
  heading.append(title,actionButton("Close","outline",()=>{panel.hidden=true}));panel.append(heading);
  const contact=document.createElement("p");contact.className="org-contact";contact.textContent="Administrator Gmail: ";
  if(org.admin_email){const mail=document.createElement("a");mail.href="mailto:"+org.admin_email;mail.textContent=org.admin_email;contact.append(mail)}else contact.append("Not available");panel.append(contact);
  const sub=document.createElement("h4");sub.textContent="Members ("+d.members.length+")";panel.append(sub);
  if(!d.members.length){const empty=document.createElement("p");empty.className="super-muted";empty.textContent="No members enrolled.";panel.append(empty)}
  d.members.forEach(member=>{
   const card=document.createElement("article");card.className="owner-member";
   const top=document.createElement("div");top.className="owner-member-top";
   const name=document.createElement("strong"),code=document.createElement("span");name.textContent=member.full_name;code.textContent="Member code: "+member.member_code;top.append(name,code);card.append(top);
   const info=document.createElement("p");info.textContent="Enrolled: "+new Date(member.created_at).toLocaleString("en-IN")+" · Attendance records: "+Number(member.attendance_count).toLocaleString("en-IN")+" · Last activity: "+(member.last_activity?new Date(member.last_activity).toLocaleString("en-IN"):"None");card.append(info);
   const details=document.createElement("details"),summary=document.createElement("summary");summary.textContent="Attendance history ("+member.attendance_records.length+" latest records)";details.append(summary);
   if(member.attendance_records.length){const list=document.createElement("ul");member.attendance_records.forEach(event=>{const li=document.createElement("li");li.textContent=event.event_type.replaceAll("_"," ")+" · "+new Date(event.marked_at).toLocaleString("en-IN");list.append(li)});details.append(list)}else{const none=document.createElement("p");none.textContent="No attendance history.";details.append(none)}
   card.append(details);panel.append(card);
  });
  panel.scrollIntoView({behavior:"smooth",block:"start"});
 }catch(e){panel.textContent=e.message}
}
async function deleteOrganization(org){
 const typed=prompt("PERMANENT ACTION: This deletes the organisation, its administrator, all members, face images and attendance history.\n\nType the exact organisation name to confirm:\n"+org.name);
 if(typed===null)return;if(typed.trim()!==org.name){alert("Name did not match. Nothing was deleted.");return}
 if(!confirm("Permanently delete "+org.name+" and all its data? This cannot be undone."))return;
 try{const d=await requestJSON("/api/superadmin/organizations/"+encodeURIComponent(org.id),{method:"DELETE",body:JSON.stringify({confirm_name:typed.trim()})});$("orgDetail").hidden=true;$("superDataMsg").textContent=d.message;await loadStats()}catch(e){alert(e.message)}
}
$("superLogin").onclick=async()=>{$("superAuthMsg").textContent="Signing in…";try{await requestJSON("/api/superadmin/login",{method:"POST",body:JSON.stringify({email:$("superEmail").value,password:$("superPassword").value})});$("superPassword").value="";showOwner()}catch(e){$("superAuthMsg").textContent=e.message}};
$("superPassword").addEventListener("keydown",e=>{if(e.key==="Enter")$("superLogin").click()});
$("superRefresh").onclick=loadStats;
$("superLogout").onclick=async()=>{try{await requestJSON("/api/superadmin/logout",{method:"POST",body:"{}"})}finally{location.reload()}};
requestJSON("/api/superadmin/stats").then(showOwner).catch(()=>{});

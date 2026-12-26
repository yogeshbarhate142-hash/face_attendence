const $=id=>document.getElementById(id);
function cameraError(e){if(e.name==="NotAllowedError")return "Camera permission denied. Allow camera access in your browser settings, then reload this page.";if(e.name==="NotFoundError")return "No camera found on this device.";if(e.name==="NotReadableError")return "Camera is busy in another app. Close other camera apps and try again.";if(e.name==="OverconstrainedError")return "This camera is unavailable. Try switching cameras.";return e.message||"Could not start camera. Check HTTPS and camera permission.";}
async function startCam(videoId,facing="user"){const v=$(videoId);const s=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:facing},width:{ideal:640},height:{ideal:480},frameRate:{ideal:15,max:20}},audio:false});v.srcObject=s;await v.play();if(videoId==="kioskVideo")startFaceGuide(v);return v}
function snap(v){if(!v||!v.videoWidth)throw Error("Enable camera and wait until video appears.");const scale=Math.min(1,640/Math.max(v.videoWidth,v.videoHeight));const c=document.createElement("canvas");c.width=Math.max(1,Math.round(v.videoWidth*scale));c.height=Math.max(1,Math.round(v.videoHeight*scale));c.getContext("2d").drawImage(v,0,0,c.width,c.height);return new Promise(resolve=>c.toBlob(resolve,"image/jpeg",.78))}
let kioskStream=null,kioskBusy=false,kioskFacing="user",kioskTimer=null,kioskAutoEnabled=false,kioskFaceAligned=false,kioskWaitForClear=false,kioskClearSince=null,kioskManualFallback=false,faceDetector=null,faceGuideFrame=null,faceGuideLastRun=0,faceGuideReady=false;
async function startFaceGuide(video){
  stopFaceGuideLoop();
  const oval=$("scanOval"),guide=$("scanGuideText"),frame=oval?.closest(".camera-frame");
  if(!oval||!guide||!frame)return;
  frame.classList.remove("face-good","face-bad","face-aligned","face-checking");
  kioskFaceAligned=false;syncAutoScanning();
  guide.textContent="LOADING FACE POSITION GUIDE";
  try{
    if(!faceDetector){
      const vision=await import("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/+esm");
      const fileset=await vision.FilesetResolver.forVisionTasks("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm");
      faceDetector=await vision.FaceDetector.createFromOptions(fileset,{baseOptions:{modelAssetPath:"https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite"},runningMode:"VIDEO",minDetectionConfidence:.55});
    }
    faceGuideReady=true;
    guide.textContent="ONE PERSON · CENTER YOUR FACE";
    const tick=now=>{
      if(!video.srcObject||video.paused||video.readyState<2)return;
      if(now-faceGuideLastRun>=125){
        faceGuideLastRun=now;
        try{
          const result=faceDetector.detectForVideo(video,now);
          const faces=result.detections||[];
          let good=false;
          if(faces.length===1){
            const b=faces[0].boundingBox,w=video.videoWidth,h=video.videoHeight;
            const cx=(b.originX+b.width/2)/w,cy=(b.originY+b.height/2)/h;
            const fw=b.width/w,fh=b.height/h;
            good=cx>=.36&&cx<=.64&&cy>=.30&&cy<=.70&&fw>=.16&&fw<=.48&&fh>=.25&&fh<=.76;
          }
          if(kioskWaitForClear){
            if(faces.length===0){if(kioskClearSince===null)kioskClearSince=now;if(now-kioskClearSince>=700){kioskWaitForClear=false;kioskClearSince=null;}}
            else kioskClearSince=null;
            kioskFaceAligned=false;
            if(kioskWaitForClear){if(frame.classList.contains("face-good"))guide.textContent="ATTENDANCE RECORDED · STEP AWAY FOR NEXT PERSON";else guide.textContent="STEP AWAY FOR NEXT PERSON";}
          }
          if(!kioskWaitForClear){
            kioskFaceAligned=good;
            if(!good){frame.classList.remove("face-good","face-checking","face-aligned");frame.classList.add("face-bad");}
            else if(!frame.classList.contains("face-good")&&!frame.classList.contains("face-checking")){frame.classList.remove("face-bad");frame.classList.add("face-aligned");}
            if(!frame.classList.contains("face-good")&&!frame.classList.contains("face-checking"))guide.textContent=faces.length>1?"ONLY ONE FACE IN FRAME":faces.length===0?"NO FACE DETECTED · MOVE INTO FRAME":good?"POSITION GOOD · CHECKING LIVENESS":"ADJUST FACE · CENTER AND MOVE CLOSER";
          }
          syncAutoScanning();
        }catch(e){
          kioskFaceAligned=false;syncAutoScanning();
          frame.classList.remove("face-good","face-checking","face-aligned");frame.classList.add("face-bad");
          guide.textContent="FACE POSITION CHECK UNAVAILABLE";
        }
      }
      faceGuideFrame=requestAnimationFrame(tick);
    };
    faceGuideFrame=requestAnimationFrame(tick);
  }catch(e){
    faceGuideReady=false;kioskFaceAligned=false;syncAutoScanning();frame.classList.remove("face-good","face-checking","face-aligned");frame.classList.add("face-bad");
    guide.textContent="FACE GUIDE UNAVAILABLE · MANUAL SCAN AVAILABLE";const fallback=$("manualScanFallback");if(fallback)fallback.hidden=false;
    console.warn("Face positioning guide could not load:",e);
  }
}
function stopFaceGuideLoop(){
  if(faceGuideFrame)cancelAnimationFrame(faceGuideFrame);
  faceGuideFrame=null;
}

function showKioskSuccess(firstName){
  const frame=$("kioskVideo")?.closest(".camera-frame");
  if(!frame)return;
  let notice=$("kioskSuccessNotice");
  if(!notice){notice=document.createElement("div");notice.id="kioskSuccessNotice";notice.className="kiosk-success-notice";notice.setAttribute("role","status");notice.setAttribute("aria-live","polite");frame.appendChild(notice);}
  notice.textContent="";
  const heading=document.createElement("strong");heading.textContent="Thank you!";
  const name=document.createElement("span");name.textContent=firstName;
  notice.append(heading,name);
  notice.classList.remove("show");
  void notice.offsetWidth;
  notice.classList.add("show");
  if(notice.hideTimer)clearTimeout(notice.hideTimer);
  notice.hideTimer=setTimeout(()=>notice.classList.remove("show"),1000);
}
function requireNextPerson(){
  // Pause auto-scanning after a server response. The next worker must leave
  // the frame before another face can be processed.
  kioskFaceAligned=false;
  if(faceGuideReady){
    kioskWaitForClear=true;
    kioskClearSince=null;
    const guide=$("scanGuideText");
    if(guide)guide.textContent="ATTENDANCE CHECKED · STEP AWAY FOR NEXT PERSON";
  }
}
function stopAutoKiosk(message="Automatic scanning stopped."){kioskAutoEnabled=false;kioskFaceAligned=false;if(kioskTimer){clearInterval(kioskTimer);kioskTimer=null}$("kioskMsg").textContent=message}
function syncAutoScanning(){const ready=kioskAutoEnabled&&kioskFaceAligned&&!!kioskStream&&!!$("kioskOrg").value.trim();if(!ready){if(kioskTimer){clearInterval(kioskTimer);kioskTimer=null}return;}if(!kioskTimer){$("kioskMsg").textContent="Face aligned. Scanning automatically…";kioskScanOnce();kioskTimer=setInterval(kioskScanOnce,3000);}}
$("cameraFlip").onclick=async()=>{try{if(kioskStream)kioskStream.getTracks().forEach(t=>t.stop());kioskFacing=kioskFacing==="environment"?"user":"environment";kioskStream=await startCam("kioskVideo",kioskFacing);$("cameraFlip").textContent=kioskFacing==="environment"?"Use front camera":"Use rear camera";kioskAutoEnabled=true;$("kioskMsg").textContent="Camera switched. Center one face in the green guide to scan automatically.";syncAutoScanning()}catch(e){$("kioskMsg").textContent=cameraError(e)}};
$("kioskCamera").onclick=async()=>{try{if(kioskStream)kioskStream.getTracks().forEach(t=>t.stop());kioskStream=await startCam("kioskVideo",kioskFacing);kioskAutoEnabled=true;$("kioskMsg").textContent="Camera ready. Center one face in the green guide to scan automatically.";syncAutoScanning()}catch(e){$("kioskMsg").textContent=cameraError(e)}};
async function kioskScanOnce(){if(kioskBusy||!kioskAutoEnabled)return;kioskBusy=true;const frame=$("kioskVideo")?.closest(".camera-frame");const guide=$("scanGuideText");try{if(frame&&kioskFaceAligned){frame.classList.remove("face-good","face-aligned");frame.classList.add("face-checking");if(guide)guide.textContent="SERVER CHECKING LIVENESS…";}const code=$("kioskOrg").value.trim();if(!code)throw Error("Enter the organization code.");const f=new FormData();f.append("org_code",code);f.append("face",await snap($("kioskVideo")),"kiosk.jpg");const r=await fetch("/api/kiosk/identify",{method:"POST",body:f});const d=await r.json();
if(d.liveness_passed===true&&frame&&(kioskFaceAligned||kioskManualFallback)){frame.classList.remove("face-checking","face-aligned","face-bad");frame.classList.add("face-good");if(guide)guide.textContent="LIVE FACE VERIFIED · IDENTITY CHECK";}
if(d.status==="liveness_failed"){requireNextPerson();if(frame){frame.classList.remove("face-good","face-checking","face-aligned");frame.classList.add("face-bad");}if(guide)guide.textContent="LIVENESS FAILED · NO ATTENDANCE";$("kioskMsg").textContent=d.message||"Live-face verification failed.";return;}
if(d.status==="liveness_unavailable"){requireNextPerson();if(frame){frame.classList.remove("face-good","face-checking","face-aligned");frame.classList.add("face-bad");}if(guide)guide.textContent="LIVENESS CHECK UNAVAILABLE";$("kioskMsg").textContent=d.error||"Liveness verification unavailable. Attendance was not recorded.";return;}
if(!r.ok)throw Error(d.error||"Kiosk scan failed.");
if(d.status==="success"){requireNextPerson();const time=new Date(d.marked_at).toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"});const fullName=String(d.member||"").trim();const firstName=fullName.split(/\s+/)[0]||"there";$("kioskMsg").textContent="✓ "+d.event_label+": "+fullName+" · "+time+" IST";showKioskSuccess(firstName);return}else if(d.status==="duplicate_scan"||d.status==="already_completed"||d.status==="already_marked"){requireNextPerson();$("kioskMsg").textContent=(d.message||"Attendance already recorded.")+(d.member?" · "+d.member:"")+" Move out of frame for the next person.";return}else{requireNextPerson();$("kioskMsg").textContent=d.message||"No match. Step out of frame and try again."}}catch(e){if(frame){frame.classList.remove("face-good","face-checking");if(kioskFaceAligned)frame.classList.add("face-aligned");}if(guide&&kioskFaceAligned)guide.textContent="POSITION GOOD · SERVER CHECK REQUIRED";$("kioskMsg").textContent=e.message;if(e.message.includes("Enter the organization code"))stopAutoKiosk(e.message)}finally{kioskBusy=false;if(kioskManualFallback){kioskManualFallback=false;kioskAutoEnabled=false;if(kioskTimer){clearInterval(kioskTimer);kioskTimer=null;}}}}

async function loadOrganizationBranding(){const code=$("kioskOrg").value.trim();if(!code){document.documentElement.style.setProperty("--org-bg-image","none");return;}try{const r=await fetch("/api/org/branding?code="+encodeURIComponent(code));const d=await r.json();if(!r.ok)throw Error(d.error);document.documentElement.style.setProperty("--org-bg-image",d.logo_url?'url("'+d.logo_url.replace(/["\\\\]/g,"")+'")':"none");}catch(e){document.documentElement.style.setProperty("--org-bg-image","none");}}
$("kioskOrg").addEventListener("change",()=>{loadOrganizationBranding();syncAutoScanning()});
$("kioskOrg").addEventListener("blur",loadOrganizationBranding);

const manualFallbackButton=$("manualScanFallback");
if(manualFallbackButton)manualFallbackButton.onclick=async()=>{
  if(!kioskStream){$("kioskMsg").textContent="Enable the camera first.";return;}
  if(!$("kioskOrg").value.trim()){$("kioskMsg").textContent="Enter the organization code first.";return;}
  kioskManualFallback=true;kioskAutoEnabled=true;
  $("kioskMsg").textContent="Manual fallback: checking this frame on the server.";
  await kioskScanOnce();
};

// An administrator can bookmark/share a kiosk URL with its organization
// code preconfigured. Workers then only need to stand in front of the camera.
const presetOrgCode=new URLSearchParams(window.location.search).get("org");
if(presetOrgCode&&presetOrgCode.trim()){
  $("kioskOrg").value=presetOrgCode.trim().toUpperCase();
  $("kioskOrg").readOnly=true;
  $("kioskOrg").setAttribute("aria-readonly","true");
  $("kioskOrg").setAttribute("title","Organization code configured by the administrator.");
  loadOrganizationBranding();
}

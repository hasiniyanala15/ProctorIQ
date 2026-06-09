/* ═══════════════════════════════════════════════════════════════
   exam.js  —  Smart Exam Proctoring Engine
   ───────────────────────────────────────────────────────────────
   Responsibilities:
     1. Load questions from Flask API
     2. Render and navigate questions
     3. Track answers and auto-save
     4. Run the countdown timer
     5. Monitor tab visibility (tab-switch detection)
     6. Monitor fullscreen exit
     7. Detect copy / paste / right-click (anti-cheat)
     8. Start webcam via getUserMedia
     9. Log violations to Flask API
    10. Show warnings and auto-submit after max violations
    11. Submit exam and navigate to results page
═══════════════════════════════════════════════════════════════ */

"use strict";

/* ──────────────────────────────────────────────────────────────
   STATE  —  everything the exam needs to track
────────────────────────────────────────────────────────────── */
const State = {
  questions:       [],          // Full question list from server
  currentIndex:    0,           // Which question is shown (0-based)
  answers:         {},          // { questionId: selectedOptionIndex }
  violations:      0,           // Number of violations detected
  remainingSecs:   30 * 60,     // Seconds left (server provides exact value)
  timerInterval:   null,        // setInterval handle for the countdown
  analysisInterval:null,        // setInterval handle for webcam/audio analysis
  submitted:       false,       // Guard: prevent double-submit
  cameraEnabled:   false,       // Webcam must be active before the exam begins
  warningQueue:    [],          // Queue violations that happen while overlay is open
  warningVisible:  false,       // Is the warning overlay currently showing?
};

/* ──────────────────────────────────────────────────────────────
   DOM REFERENCES  —  grab once, reuse everywhere
────────────────────────────────────────────────────────────── */
const DOM = {
  // Header
  timerDisplay:      document.getElementById("timerDisplay"),
  timerWrap:         document.getElementById("timerDisplay")?.closest(".timer-wrap"),
  trustScoreDisplay: document.getElementById("trustScoreDisplay"),
  violationBadge:    document.getElementById("violationBadge"),
  violationCountDisplay: document.getElementById("violationCountDisplay"),
  studentName:       document.getElementById("studentName"),
  camDot:            document.getElementById("camDot"),
  camLabel:          document.getElementById("camLabel"),
  recDot:            document.getElementById("recDot"),

  // Question area
  qNumber:           document.getElementById("qNumber"),
  qOf:               document.getElementById("qOf"),
  qSubject:          document.getElementById("qSubject"),
  qText:             document.getElementById("qText"),
  optionsList:       document.getElementById("optionsList"),
  progressBar:       document.getElementById("progressBar"),
  qIndicator:        document.getElementById("qIndicator"),
  prevBtn:           document.getElementById("prevBtn"),
  nextBtn:           document.getElementById("nextBtn"),
  submitBtn:         document.getElementById("submitBtn"),
  questionDots:      document.getElementById("questionDots"),

  // Webcam
  webcamVideo:       document.getElementById("webcamVideo"),
  captureCanvas:     document.getElementById("captureCanvas"),
  camOverlay:        document.getElementById("camOverlay"),

  // Overlays
  warningOverlay:    document.getElementById("warningOverlay"),
  warningTitle:      document.getElementById("warningTitle"),
  warningText:       document.getElementById("warningText"),
  fullscreenRestoreOverlay: document.getElementById("fullscreenRestoreOverlay"),
  btnRestoreFullscreen: document.getElementById("btnRestoreFullscreen"),
  warningTrustScore: document.getElementById("warningTrustScore"),
  dismissWarning:    document.getElementById("dismissWarning"),
  autoSubmitOverlay: document.getElementById("autoSubmitOverlay"),
};

/* ══════════════════════════════════════════════════════════════
   SECTION 1 — INITIALISATION
══════════════════════════════════════════════════════════════ */

window.addEventListener("DOMContentLoaded", async () => {
  const sessionInfo = await fetchSessionStatus();
  if (!sessionInfo) {
    return;
  }

  DOM.studentName.textContent = sessionInfo.student_name || "Student";
  State.remainingSecs          = sessionInfo.remaining_secs || State.remainingSecs;
  State.violations             = sessionInfo.violations !== undefined ? sessionInfo.violations : 0;
  updateViolationsUI();

  if (sessionInfo.submitted) {
    window.location.href = "/result";
    return;
  }

  // 1b. Load questions and session info from server
  await loadExamData();

  // 1c. Start webcam before continuing with the exam.
  const cameraOk = await startWebcam();
  if (!cameraOk) {
    alert("Webcam access is required to continue. Please return to the dashboard and enable your camera.");
    window.location.href = "/dashboard";
    return;
  }

  const overlay = document.getElementById("startFullscreenOverlay");
  const btn = document.getElementById("btnEnterFullscreen");
  
  if (overlay && btn) {
      btn.addEventListener("click", () => {
          requestFullscreen();
          overlay.style.display = "none";
          
          // 1e. Attach all proctoring event listeners
          attachProctoringListeners();
        
          // 1f. Render the first question
          renderQuestion(0);
        
          // 1g. Start the countdown timer
          startTimer();
      });
  } else {
      // Fallback just in case
      requestFullscreen();
      attachProctoringListeners();
      renderQuestion(0);
      startTimer();
  }
});

async function fetchSessionStatus() {
  try {
    const res = await fetch("/api/session-status", { credentials: "same-origin" });
    const data = await res.json();

    if (!res.ok) {
      window.location.href = "/";
      return null;
    }

    return data;
  } catch (err) {
    console.error("fetchSessionStatus error:", err);
    window.location.href = "/";
    return null;
  }
}

/* ──────────────────────────────────────────────────────────────
   Load questions + session info via Fetch API
────────────────────────────────────────────────────────────── */
async function loadExamData() {
  try {
    // Fetch questions (correct answers are stripped server-side)
    const qRes  = await fetch("/api/questions", { credentials: "same-origin" });
    const qData = await qRes.json();
    if (!qRes.ok) throw new Error(qData.error || "Failed to load questions");

    State.questions     = qData.questions;
    DOM.qOf.textContent = `of ${State.questions.length}`;

    if (qData.remaining_secs !== undefined) {
        State.remainingSecs = qData.remaining_secs;
        updateTimerDisplay();
    }

    // Build the sidebar question dots
    buildQuestionDots();

  } catch (err) {
    console.error("loadExamData error:", err);
    alert("Could not load exam. Please refresh.");
  }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 2 — QUESTION RENDERING
══════════════════════════════════════════════════════════════ */

/**
 * Render the question at `index` and update all surrounding UI.
 * @param {number} index  Zero-based question index
 */
function renderQuestion(index) {
  const q   = State.questions[index];
  if (!q) return;

  State.currentIndex = index;

  // ── Question text & meta ─────────────────────────────────────
  DOM.qNumber.textContent   = `Q ${index + 1}`;
  DOM.qOf.textContent       = `of ${State.questions.length}`;
  DOM.qSubject.textContent  = q.subject || "General";
  DOM.qText.textContent     = q.text;
  DOM.qIndicator.textContent = `${index + 1} / ${State.questions.length}`;

  // ── Progress bar width ───────────────────────────────────────
  const pct = ((index + 1) / State.questions.length) * 100;
  DOM.progressBar.style.width = pct + "%";

  // ── Options ──────────────────────────────────────────────────
  DOM.optionsList.innerHTML = "";                           // Clear old options
  const letters = ["A", "B", "C", "D"];
  const saved   = State.answers[q.id];                    // Previously selected option

  q.options.forEach((optText, i) => {
    const div = document.createElement("div");
    div.className = "option-item" + (saved === i ? " selected" : "");
    div.dataset.index = i;
    
    const letterSpan = document.createElement("span");
    letterSpan.className = "option-letter";
    letterSpan.textContent = letters[i];
    
    const textSpan = document.createElement("span");
    textSpan.className = "option-text";
    textSpan.textContent = optText;
    
    div.appendChild(letterSpan);
    div.appendChild(textSpan);
    
    // Click -> select this option
    div.addEventListener("click", () => selectOption(q.id, i));
    DOM.optionsList.appendChild(div);
  });

  // ── Navigation button states ─────────────────────────────────
  DOM.prevBtn.disabled = index === 0;
  DOM.nextBtn.disabled = index === State.questions.length - 1;

  // Keep the submit button visible throughout the exam.
  DOM.submitBtn.classList.remove("hidden");
  if (index === State.questions.length - 1) {
    DOM.nextBtn.classList.add("hidden");
  } else {
    DOM.nextBtn.classList.remove("hidden");
  }

  // ── Highlight the active dot in sidebar ──────────────────────
  updateDots();
}

/**
 * Select an answer option for the given question.
 * Updates local state and saves to server.
 */
function selectOption(questionId, optionIndex) {
  // Update visual selection
  document.querySelectorAll(".option-item").forEach((el, i) => {
    el.classList.toggle("selected", i === optionIndex);
  });

  // Save locally
  State.answers[questionId] = optionIndex;

  // Update sidebar dot to "answered" state
  updateDots();

  // Auto-save to server (fire-and-forget)
  saveAnswerToServer(questionId, optionIndex);
}

/** Move forward (+1) or backward (-1) between questions. */
function navigate(direction) {
  const next = State.currentIndex + direction;
  if (next >= 0 && next < State.questions.length) {
    renderQuestion(next);
  }
}
window.navigate = navigate;   // Expose for inline onclick attributes
async function logout() {
  try {
    await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
  } catch (err) {
    console.warn("Logout request failed:", err);
  }

  sessionStorage.removeItem("student_name");
  sessionStorage.removeItem("session_id");
  sessionStorage.removeItem("remaining_minutes");
  window.location.href = "/";
}
window.logout = logout;
/* ──────────────────────────────────────────────────────────────
   Build / refresh sidebar question dots
────────────────────────────────────────────────────────────── */
function buildQuestionDots() {
  DOM.questionDots.innerHTML = "";
  const grouped = new Map();

  State.questions.forEach((q, index) => {
    const subject = q.subject || "General";
    if (!grouped.has(subject)) {
      grouped.set(subject, []);
    }
    grouped.get(subject).push({ q, index });
  });

  grouped.forEach((items, subject) => {
    const groupEl = document.createElement("div");
    groupEl.className = "subject-group";

    const title = document.createElement("div");
    title.className = "subject-group-title";
    title.textContent = subject;
    groupEl.appendChild(title);

    const dotsWrap = document.createElement("div");
    dotsWrap.className = "subject-dots";

    items.forEach(({ q, index }) => {
      const dot = document.createElement("div");
      dot.className = "q-dot";
      dot.textContent = index + 1;
      dot.title = `${subject} • Question ${index + 1}`;
      dot.addEventListener("click", () => renderQuestion(index));
      dotsWrap.appendChild(dot);
    });

    groupEl.appendChild(dotsWrap);
    DOM.questionDots.appendChild(groupEl);
  });
}

function updateDots() {
  const dots = DOM.questionDots.querySelectorAll(".q-dot");
  dots.forEach((dot, i) => {
    const q = State.questions[i];
    dot.className = "q-dot";
    if (i === State.currentIndex) dot.classList.add("current");
    else if (State.answers[q?.id] !== undefined) dot.classList.add("answered");
  });
}

/* ══════════════════════════════════════════════════════════════
   SECTION 3 — COUNTDOWN TIMER
══════════════════════════════════════════════════════════════ */

function startTimer() {
  // Update immediately, then every second
  updateTimerDisplay();

  State.timerInterval = setInterval(() => {
    if (State.submitted) { clearInterval(State.timerInterval); return; }

    State.remainingSecs -= 1;
    updateTimerDisplay();

    // Time's up → auto-submit
    if (State.remainingSecs <= 0) {
      clearInterval(State.timerInterval);
      triggerAutoSubmit("Time limit reached");
    }
  }, 1000);
}

function updateTimerDisplay() {
  const m = Math.floor(State.remainingSecs / 60);
  const s = State.remainingSecs % 60;
  const formatted = `${String(m).padStart(2,"0")}:${String(s).padStart(2,"0")}`;
  DOM.timerDisplay.textContent = formatted;

  // Turn timer red and pulsing in the last 5 minutes
  if (State.remainingSecs <= 300) {
    DOM.timerWrap?.classList.add("urgent");
  }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 4 — WEBCAM MONITORING (getUserMedia)
══════════════════════════════════════════════════════════════ */

async function startWebcam() {
  let stream = null;
  try {
    // Request camera and microphone separately so microphone failures are recorded clearly.
    const videoStream = await navigator.mediaDevices.getUserMedia({
      video: { width: 640, height: 480, facingMode: "user" },
      audio: false,
    });

    let audioStream = null;
    try {
      audioStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    } catch (audioErr) {
      console.warn("Microphone error:", audioErr.message);
      await logViolation("microphone_denied", "Student denied microphone access or no microphone is available.");
      alert("Microphone access is required for proctoring. Please allow microphone access and re-enter the exam.");
      videoStream.getTracks().forEach(track => track.stop());
      State.cameraEnabled = false;
      return false;
    }

    stream = new MediaStream([
      ...videoStream.getVideoTracks(),
      ...audioStream.getAudioTracks(),
    ]);

    DOM.webcamVideo.srcObject = stream;
    State.cameraEnabled = true;

    // Hide the "camera inactive" overlay once feed is live
    DOM.webcamVideo.onloadedmetadata = () => {
      DOM.camOverlay.classList.add("active");  // Hides the overlay
      DOM.camDot.classList.add("active");
      DOM.camLabel.textContent = "LIVE";
      DOM.recDot.classList.add("live");
    };

    // Setup Audio Context for raw PCM data extraction
    const audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const source = audioContext.createMediaStreamSource(stream);
    const processor = audioContext.createScriptProcessor(4096, 1, 1);
    
    let audioBuffer = [];
    processor.onaudioprocess = (e) => {
      const channelData = e.inputBuffer.getChannelData(0);
      audioBuffer.push(new Float32Array(channelData));
    };
    source.connect(processor);
    processor.connect(audioContext.destination);

    // Start periodic analysis
    State.analysisInterval = setInterval(() => {
        if (State.submitted) {
            clearInterval(State.analysisInterval);
            processor.disconnect();
            source.disconnect();
            return;
        }
        
        // 1. Capture Video Frame
        let videoBase64 = null;
        if (DOM.captureCanvas && DOM.webcamVideo.readyState === DOM.webcamVideo.HAVE_ENOUGH_DATA) {
            DOM.captureCanvas.width = DOM.webcamVideo.videoWidth;
            DOM.captureCanvas.height = DOM.webcamVideo.videoHeight;
            const ctx = DOM.captureCanvas.getContext('2d');
            ctx.drawImage(DOM.webcamVideo, 0, 0, DOM.captureCanvas.width, DOM.captureCanvas.height);
            videoBase64 = DOM.captureCanvas.toDataURL('image/jpeg', 0.5);
        }
        
        // 2. Capture Audio Chunk
        let audioBase64 = null;
        if (audioBuffer.length > 0) {
            // Flatten the chunks
            const totalLength = audioBuffer.reduce((acc, val) => acc + val.length, 0);
            const flatBuffer = new Float32Array(totalLength);
            let offset = 0;
            for (let chunk of audioBuffer) {
                flatBuffer.set(chunk, offset);
                offset += chunk.length;
            }
            audioBuffer = []; // Reset buffer
            
            // Convert to base64
            let binary = '';
            const bytes = new Uint8Array(flatBuffer.buffer);
            for (let i = 0; i < bytes.byteLength; i++) {
                binary += String.fromCharCode(bytes[i]);
            }
            audioBase64 = btoa(binary);
        }
        
        // Send to backend
        fetch("/api/proctor/analyze", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                video_frame: videoBase64,
                audio_chunk: audioBase64
            })
        }).then(async r => {
            const data = await r.json();
            if (!r.ok) throw new Error(data.error || "Proctor analysis failed");
            return data;
        }).then(data => {
            if (data.new_violations && data.new_violations.length > 0) {
                data.new_violations.forEach(v => {
                    showWarning("Proctoring Alert", v.details);
                });
            }
            State.violations = data.violations !== undefined ? data.violations : State.violations;
            updateViolationsUI();
            if (data.auto_submit && !State.submitted) {
                triggerAutoSubmit(data.auto_submit_reason || "Critical violation detected");
            }
        }).catch(err => console.error("Proctor analyze error:", err));
        
    }, 3000); // Analyze every 3 seconds

    return true;
    } catch (err) {
      // Camera access denied or unavailable -> log as violation
      console.warn("Webcam error:", err.message);
      const isSecure = window.isSecureContext;
      if (!isSecure) {
          alert("Camera access requires HTTPS or localhost. If you are accessing via IP, the browser will block the camera.");
      } else {
          alert("Webcam access is required to continue. Please return to the dashboard and enable your camera.");
      }
      DOM.camDot.style.background = "var(--red)";
      DOM.camLabel.textContent = "ERR";
      await logViolation("webcam_denied", "Student denied webcam access or camera is unavailable.");
      if (stream) stream.getTracks().forEach(track => track.stop());
      State.cameraEnabled = false;
      return false;
    }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 5 — PROCTORING EVENT LISTENERS
══════════════════════════════════════════════════════════════ */

function attachProctoringListeners() {

  // ── 5a. Tab / window visibility change ──────────────────────
  // Fires when the user Alt-Tabs, switches browser tabs, minimises, etc.
  let tabSwitchTimer;
  let tabSwitchLogged = false;
  const logTabSwitch = () => {
    if (State.submitted || tabSwitchLogged) return;
    tabSwitchLogged = true;
    logViolation("tab_switch", "Student switched browser tabs, minimized the exam, or moved focus away from the exam window.");
    showWarning(
      "Tab Switch Detected!",
      "You left the exam tab. This has been recorded as a violation."
    );
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !State.submitted) {
      tabSwitchTimer = setTimeout(() => {
        logTabSwitch();
      }, 800);
    } else {
      clearTimeout(tabSwitchTimer);
      tabSwitchLogged = false;
    }
  });

  window.addEventListener("blur", () => {
    if (!State.submitted) {
      tabSwitchTimer = setTimeout(logTabSwitch, 1200);
    }
  });

  window.addEventListener("focus", () => {
    clearTimeout(tabSwitchTimer);
    tabSwitchLogged = false;
  });

  // ── 5c. Fullscreen exit ──────────────────────────────────────
  const updateFullscreenState = () => {
    const isFullscreen = !!(document.fullscreenElement || document.webkitFullscreenElement || document.mozFullScreenElement);
    if (!isFullscreen && !State.submitted) {
      logViolation("fullscreen_exit", "Student exited fullscreen mode.");
      showWarning(
        "Fullscreen Exited!",
        "You must remain in fullscreen during the exam."
      );
      DOM.fullscreenRestoreOverlay?.classList.remove("hidden");
    } else {
      DOM.fullscreenRestoreOverlay?.classList.add("hidden");
    }
  };

  document.addEventListener("fullscreenchange", updateFullscreenState);
  document.addEventListener("webkitfullscreenchange", updateFullscreenState);
  document.addEventListener("mozfullscreenchange", updateFullscreenState);

  DOM.btnRestoreFullscreen?.addEventListener("click", () => {
    requestFullscreen();
    DOM.fullscreenRestoreOverlay?.classList.add("hidden");
  });

  updateFullscreenState();

  // ── 5d. Right-click disabled (anti-copy) ────────────────────
  document.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    logViolation("right_click", "Student attempted to right-click.");
    showWarning("Right-Click Blocked!", "Right-clicking is not allowed during the exam.");
  });

  // ── 5e. Copy / Cut disabled ──────────────────────────────────
  document.addEventListener("copy", (e) => {
    e.preventDefault();
    logViolation("copy_attempt", "Student attempted to copy text.");
    showWarning("Copy Blocked!", "Copying exam content is not allowed.");
  });
  document.addEventListener("cut", (e) => {
    e.preventDefault();
    logViolation("cut_attempt", "Student attempted to cut text.");
  });

  // ── 5f. Keyboard shortcuts that could cheat ──────────────────
  document.addEventListener("keydown", (e) => {
    const blocked = [
      e.ctrlKey && e.key === "c",   // Copy
      e.ctrlKey && e.key === "v",   // Paste
      e.ctrlKey && e.key === "u",   // View source
      e.ctrlKey && e.key === "s",   // Save page
      e.ctrlKey && e.key === "p",   // Print
      e.ctrlKey && e.key === "a",   // Select all
      e.key === "F12",              // DevTools
      e.key === "PrintScreen",      // Screenshot
      e.altKey && e.key === "Tab",  // Alt+Tab (some OSes)
    ];

    if (blocked.some(Boolean)) {
      e.preventDefault();
      logViolation("keyboard_shortcut", `Blocked key: ${e.key}`);
    }
  });

  // ── 5g. Dismiss warning button ───────────────────────────────
  DOM.dismissWarning.addEventListener("click", () => {
    hideWarning();
  });
}

/* ──────────────────────────────────────────────────────────────
   Request fullscreen on the document element
────────────────────────────────────────────────────────────── */
function requestFullscreen() {
  const el = document.documentElement;
  const request =
    el.requestFullscreen ||
    el.webkitRequestFullscreen ||
    el.mozRequestFullScreen;

  if (!request) {
    logViolation("fullscreen_exit", "Fullscreen mode is not supported by this browser.");
    return;
  }

  Promise.resolve(request.call(el)).catch(() => {
    if (!State.submitted) {
      logViolation("fullscreen_exit", "Fullscreen mode was not granted or was blocked by the browser.");
      showWarning("Fullscreen Required!", "Please keep the exam in fullscreen mode.");
    }
  });
}

/* ══════════════════════════════════════════════════════════════
   SECTION 6 — VIOLATION SYSTEM
══════════════════════════════════════════════════════════════ */

/**
 * Send a violation to the Flask API.
 * @param {string} type     Short identifier, e.g. "tab_switch"
 * @param {string} details  Human-readable description
 */
async function logViolation(type, details) {
  try {
    const res  = await fetch("/api/violation", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type, details }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Violation log failed");

    // Sync local violations with server's authoritative score
    State.violations = data.violations !== undefined ? data.violations : State.violations;
    updateViolationsUI();

    // Server signals auto-submit
    if (data.auto_submit && !State.submitted) {
      triggerAutoSubmit(data.auto_submit_reason || "Critical violation detected");
    }

    return data;

  } catch (err) {
    console.error("logViolation network error:", err);
    return null;
  }
}

/** Update the violations badge in the header. */
function updateViolationsUI() {
  if (DOM.violationCountDisplay) DOM.violationCountDisplay.textContent = State.violations;
  if (DOM.warningTrustScore) DOM.warningTrustScore.textContent = State.violations;

  if (State.violations > 0) {
    DOM.violationBadge.classList.add("active");
  } else {
    DOM.violationBadge.classList.remove("active");
  }
  
  if (State.violations >= 3) {
      DOM.violationBadge.style.background = "rgba(255, 71, 87, 0.2)";
      DOM.violationBadge.style.color = "#ff4757";
      DOM.violationBadge.style.border = "1px solid rgba(255, 71, 87, 0.5)";
      if (DOM.warningTrustScore) DOM.warningTrustScore.style.color = "#ff4757";
  } else if (State.violations > 0) {
      DOM.violationBadge.style.background = "rgba(255, 165, 2, 0.2)";
      DOM.violationBadge.style.color = "#ffa502";
      DOM.violationBadge.style.border = "1px solid rgba(255, 165, 2, 0.5)";
      if (DOM.warningTrustScore) DOM.warningTrustScore.style.color = "#ffa502";
  } else {
      DOM.violationBadge.style.background = "rgba(79, 169, 255, 0.1)";
      DOM.violationBadge.style.color = "#8ea1ff";
      DOM.violationBadge.style.border = "1px solid rgba(79, 169, 255, 0.2)";
      if (DOM.warningTrustScore) DOM.warningTrustScore.style.color = "var(--cyan)";
  }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 7 — WARNING OVERLAY
══════════════════════════════════════════════════════════════ */

/**
 * Show the warning overlay with a custom message.
 * If a warning is already visible, the next one is queued.
 */
function showWarning(title, message) {
  if (State.submitted) return;

  if (State.warningVisible) {
    // Queue this warning to show after the current one is dismissed
    State.warningQueue.push({ title, message });
    return;
  }

  DOM.warningTitle.textContent = title;
  DOM.warningText.textContent  = message;
  DOM.warningOverlay.classList.remove("hidden");
  State.warningVisible = true;
  
  // Play a quick beep sound
  try {
      const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const oscillator = audioCtx.createOscillator();
      const gainNode = audioCtx.createGain();
      oscillator.connect(gainNode);
      gainNode.connect(audioCtx.destination);
      oscillator.type = "sine";
      oscillator.frequency.setValueAtTime(440, audioCtx.currentTime); // A4 note
      gainNode.gain.setValueAtTime(0.1, audioCtx.currentTime);
      oscillator.start();
      setTimeout(() => oscillator.stop(), 500);
  } catch (e) {
      console.log("Audio alert failed", e);
  }

  // Briefly pause the timer visual during warning (timer still runs server-side)
}

function hideWarning() {
  DOM.warningOverlay.classList.add("hidden");
  State.warningVisible = false;

  // Show next queued warning, if any
  if (State.warningQueue.length > 0) {
    const next = State.warningQueue.shift();
    setTimeout(() => showWarning(next.title, next.message), 200);
  }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 8 — AUTO-SUBMIT
══════════════════════════════════════════════════════════════ */

/**
 * Show the auto-submit overlay, then submit after a brief delay.
 * @param {string} reason  Why auto-submit was triggered
 */
async function triggerAutoSubmit(reason) {
  if (State.submitted) return;
  State.submitted = true;
  if (State.timerInterval) clearInterval(State.timerInterval);

  DOM.autoSubmitOverlay.classList.remove("hidden");
  
  const reasonElem = document.getElementById("autoSubmitReason");
  if (reasonElem) reasonElem.textContent = reason;

  setTimeout(() => {
    doSubmit(true);
  }, 3000);
}

/* ══════════════════════════════════════════════════════════════
   SECTION 9 — EXAM SUBMISSION
══════════════════════════════════════════════════════════════ */

/** Called by the "Submit Exam" button. */
async function submitExam() {
  if (State.submitted) return;

  // Confirmation dialog
  const confirmed = confirm(
    `You have answered ${Object.keys(State.answers).length} of ${State.questions.length} questions.\n\nAre you sure you want to submit?`
  );
  if (!confirmed) return;

  await doSubmit(false);
}
window.submitExam = submitExam;   // Expose for inline onclick

/**
 * Core submit logic — called by both the button and auto-submit.
 * @param {boolean} isAuto  Whether this is an automatic submission
 */
async function doSubmit(isAuto) {
  if (State.submitted) return;
  State.submitted = true;
  clearInterval(State.timerInterval);   // Stop the countdown

  try {
    const res  = await fetch("/api/submit", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers: State.answers }),
    });
    const data = await res.json();

    if (!res.ok) throw new Error(data.error || "Submission failed");

    // Store result in sessionStorage so result.html can read it
    sessionStorage.setItem("exam_result", JSON.stringify(data));

    // Navigate to the result page
    window.location.href = "/result";

  } catch (err) {
    console.error("Submit error:", err);
    State.submitted = false;   // Allow retry
    alert("Submission failed. Please try again.");
  }
}

/* ══════════════════════════════════════════════════════════════
   SECTION 10 — SERVER AUTO-SAVE (answers)
══════════════════════════════════════════════════════════════ */

/**
 * Send a single answer to the server for persistence.
 * Fire-and-forget — errors are silently logged.
 */
async function saveAnswerToServer(questionId, answerIndex) {
  try {
    await fetch("/api/save-answer", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question_id: questionId, answer_index: answerIndex }),
    });
  } catch (err) {
    console.error("saveAnswer error:", err);
  }
}

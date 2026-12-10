/* The Lost & Found Detective — Progressive Enhancement Animations & Accessibility */

(function () {
  "use strict";

  document.documentElement.classList.add("js");

  const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  const pointerFineQuery = window.matchMedia("(hover: hover) and (pointer: fine)");
  const isReducedMotion = () => reducedMotionQuery.matches;

  function announce(message) {
    const live = document.getElementById("live-status");
    if (live) {
      live.textContent = message;
    }
  }

  function showToast(message) {
    const region = document.getElementById("toast-region");
    if (!region) {
      return;
    }
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    region.appendChild(toast);
    window.setTimeout(function () {
      toast.remove();
    }, 3200);
  }

  // 1. Theme Toggle (localStorage wrapped in try/catch; defaults to dark or saved preference)
  (function initTheme() {
    const root = document.documentElement;
    const toggle = document.getElementById("theme-toggle");

    function getSavedTheme() {
      try {
        return window.localStorage.getItem("lfd-theme");
      } catch {
        return null;
      }
    }

    function saveTheme(theme) {
      try {
        window.localStorage.setItem("lfd-theme", theme);
      } catch {
        // Ignore storage errors in restricted contexts
      }
    }

    function applyTheme(theme) {
      root.setAttribute("data-theme", theme);
      if (toggle) {
        const isLight = theme === "light";
        toggle.setAttribute("aria-pressed", String(isLight));
        toggle.setAttribute(
          "aria-label",
          isLight ? "Switch to dark theme" : "Switch to light theme"
        );
      }
    }

    const saved = getSavedTheme();
    if (saved === "light" || saved === "dark") {
      applyTheme(saved);
    } else if (window.matchMedia("(prefers-color-scheme: light)").matches) {
      applyTheme("light");
    } else {
      applyTheme("dark");
    }

    if (toggle) {
      toggle.addEventListener("click", function () {
        const current = root.getAttribute("data-theme") === "light" ? "light" : "dark";
        const next = current === "light" ? "dark" : "light";
        applyTheme(next);
        saveTheme(next);
        showToast("Switched to " + next + " theme");
      });
    }
  })();

  // 2. Live IST Clock in Hero Mono Line
  (function initIstClock() {
    const clockEl = document.getElementById("live-ist-clock");
    if (!clockEl) {
      return;
    }
    function updateClock() {
      if (document.hidden) {
        return;
      }
      try {
        const now = new Date();
        const fmt = new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Kolkata",
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        });
        const parts = Object.fromEntries(
          fmt.formatToParts(now).map(function (p) {
            return [p.type, p.value];
          })
        );
        clockEl.textContent =
          parts.year + "-" + parts.month + "-" + parts.day + " " + parts.hour + ":" + parts.minute + " IST";
      } catch {
        // Keep static IST fallback text
      }
    }
    updateClock();
    window.setInterval(updateClock, 30000);
  })();

  // 3. Navbar Glass Scroll + Hero Drift + Opposite Card Parallax (rAF-throttled passive scroll)
  (function initScrollMotion() {
    const header = document.getElementById("site-header");
    const heroDrift = document.querySelector("[data-hero-drift]");
    const parallaxCards = Array.from(document.querySelectorAll("[data-parallax-card]"));
    let scrollRaf = 0;

    function updateOnScroll() {
      scrollRaf = 0;
      const y = window.scrollY || window.pageYOffset || 0;
      if (header) {
        header.classList.toggle("is-scrolled", y > 50);
      }
      if (isReducedMotion()) {
        if (heroDrift) {
          heroDrift.style.setProperty("--hero-shift", "0px");
          heroDrift.style.setProperty("--hero-opacity", "1");
        }
        parallaxCards.forEach(function (card) {
          card.style.setProperty("--card-parallax-y", "0px");
        });
        return;
      }
      if (heroDrift) {
        const shift = Math.min(48, y * 0.16);
        const opacity = Math.max(0.45, 1 - y / 560);
        heroDrift.style.setProperty("--hero-shift", (-shift).toFixed(1) + "px");
        heroDrift.style.setProperty("--hero-opacity", opacity.toFixed(3));
      }
      if (parallaxCards.length > 0 && window.innerWidth >= 768) {
        const vh = window.innerHeight || 800;
        parallaxCards.forEach(function (card) {
          const dir = card.getAttribute("data-parallax-card") === "up" ? -1 : 1;
          const rect = card.getBoundingClientRect();
          const centerOffset = (rect.top + rect.height / 2 - vh / 2) / vh;
          const delta = Math.max(-18, Math.min(18, centerOffset * 24 * dir));
          card.style.setProperty("--card-parallax-y", delta.toFixed(1) + "px");
        });
      } else {
        parallaxCards.forEach(function (card) {
          card.style.setProperty("--card-parallax-y", "0px");
        });
      }
    }

    window.addEventListener(
      "scroll",
      function () {
        if (!scrollRaf) {
          scrollRaf = window.requestAnimationFrame(updateOnScroll);
        }
      },
      { passive: true }
    );
    updateOnScroll();
  })();

  // 4. Button Click Ripple (transform + opacity only)
  document.addEventListener("click", function (evt) {
    if (isReducedMotion()) {
      return;
    }
    const btn = evt.target && evt.target.closest ? evt.target.closest(".btn") : null;
    if (!btn) {
      return;
    }
    const rect = btn.getBoundingClientRect();
    const ripple = document.createElement("span");
    ripple.className = "btn-ripple";
    ripple.style.left = (evt.clientX - rect.left) + "px";
    ripple.style.top = (evt.clientY - rect.top) + "px";
    btn.appendChild(ripple);
    window.setTimeout(function () {
      ripple.remove();
    }, 520);
  });

  // 5. Hero Spotlight + Headline Word Reveal + Count-Up + Agent Node Sequence
  (function initHomeEffects() {
    const hero = document.querySelector(".hero-spotlight");
    if (hero && pointerFineQuery.matches && !isReducedMotion()) {
      let rafId = 0;
      let targetX = 120;
      let targetY = 80;

      hero.addEventListener(
        "pointermove",
        function (evt) {
          if (document.hidden) {
            return;
          }
          const rect = hero.getBoundingClientRect();
          targetX = evt.clientX - rect.left;
          targetY = evt.clientY - rect.top;
          hero.classList.add("spotlight-active");
          if (!rafId) {
            rafId = window.requestAnimationFrame(function () {
              hero.style.setProperty("--spot-x", targetX + "px");
              hero.style.setProperty("--spot-y", targetY + "px");
              rafId = 0;
            });
          }
        },
        { passive: true }
      );

      hero.addEventListener("pointerleave", function () {
        hero.classList.remove("spotlight-active");
      });
    }

    const headline = document.querySelector("[data-reveal-words]");
    if (headline && !isReducedMotion()) {
      const words = (headline.textContent || "").trim().split(/\s+/);
      headline.textContent = "";
      headline.classList.add("reveal-words-ready");
      words.forEach(function (word, idx) {
        const span = document.createElement("span");
        span.className = "word-piece";
        span.style.setProperty("--word-idx", String(idx));
        span.textContent = word;
        headline.appendChild(span);
      });
      window.requestAnimationFrame(function () {
        headline.classList.add("reveal-words-active");
      });
    }

    // Stat count-up
    document.querySelectorAll("[data-countup]").forEach(function (el) {
      const target = parseInt(el.getAttribute("data-countup") || "0", 10);
      if (!target || isReducedMotion() || typeof IntersectionObserver === "undefined") {
        return;
      }
      let started = false;
      const obs = new IntersectionObserver(
        function (entries) {
          if (started || !entries[0].isIntersecting) {
            return;
          }
          started = true;
          obs.disconnect();
          const start = performance.now();
          const dur = 600;
          function tick(now) {
            if (document.hidden) {
              el.textContent = String(target);
              return;
            }
            const progress = Math.min(1, (now - start) / dur);
            el.textContent = String(Math.round(target * progress));
            if (progress < 1) {
              window.requestAnimationFrame(tick);
            }
          }
          window.requestAnimationFrame(tick);
        },
        { threshold: 0.2 }
      );
      obs.observe(el);
    });

    // Multi-agent sequence pulse
    const seqContainer = document.querySelector("[data-agent-sequence]");
    const wfSection = document.querySelector(".workflow-section");
    if (seqContainer && wfSection && !isReducedMotion()) {
      wfSection.classList.add("workflow-animate");
      const nodes = Array.from(seqContainer.querySelectorAll("[data-agent-step]"));
      let stepIdx = 0;
      window.setInterval(function () {
        if (document.hidden || nodes.length === 0) {
          return;
        }
        nodes.forEach(function (n, idx) {
          n.classList.toggle("agent-lit", idx === stepIdx);
        });
        stepIdx = (stepIdx + 1) % nodes.length;
      }, 1000);
    }
  })();

  // 6. Scroll Reveal Sections & Cards
  (function initScrollReveal() {
    if (isReducedMotion() || typeof IntersectionObserver === "undefined") {
      return;
    }
    const sections = document.querySelectorAll(".reveal-section");
    sections.forEach(function (sec) {
      const cards = sec.querySelectorAll("[data-reveal-card]");
      cards.forEach(function (card, idx) {
        card.style.setProperty("--stagger", String(Math.min(idx, 6)));
      });
      sec.classList.add("reveal-ready");
      const obs = new IntersectionObserver(
        function (entries) {
          if (entries[0].isIntersecting) {
            sec.classList.add("reveal-visible");
            obs.disconnect();
          }
        },
        { threshold: 0.08 }
      );
      obs.observe(sec);
    });
  })();

  // 7. Animated SVG Score Rings & Breakdown Bars
  (function initScoreVisuals() {
    const circumference = 2 * Math.PI * 26;
    document.querySelectorAll("[data-score-ring]").forEach(function (wrap) {
      const pct = Math.max(0, Math.min(100, Number(wrap.getAttribute("data-score-ring") || "0")));
      const fg = wrap.querySelector(".score-ring-fg");
      if (!fg) {
        return;
      }
      const offset = circumference * (1 - pct / 100);
      if (isReducedMotion()) {
        fg.style.setProperty("--ring-target", offset.toFixed(2));
        return;
      }
      fg.style.setProperty("--ring-target", circumference.toFixed(2));
      window.requestAnimationFrame(function () {
        fg.style.setProperty("--ring-target", offset.toFixed(2));
      });
    });

    document.querySelectorAll(".bar-fill[data-bar-value]").forEach(function (bar, idx) {
      const val = Math.max(0, Math.min(1, Number(bar.getAttribute("data-bar-value") || "0")));
      if (isReducedMotion()) {
        bar.style.setProperty("--bar-scale", String(val));
        return;
      }
      bar.style.setProperty("--bar-scale", "0");
      bar.style.transitionDelay = (idx % 4) * 70 + "ms";
      window.requestAnimationFrame(function () {
        bar.style.setProperty("--bar-scale", String(val));
      });
    });
  })();

  // 8. Drag-and-Drop Upload Zone + Client Image Resize (1600px, JPEG 0.85) + Scan Preview
  const photoInput = document.getElementById("photo");
  const dropzone = document.getElementById("upload-dropzone");
  const previewContainer = document.getElementById("photo-preview-container");
  const previewImg = document.getElementById("photo-preview");
  const photoError = document.getElementById("photo-error");

  function resizeImageForUpload(file, maxDim, quality) {
    return new Promise(function (resolve, reject) {
      const reader = new FileReader();
      reader.onerror = function () {
        reject(new Error("Could not read image."));
      };
      reader.onload = function (evt) {
        const img = new Image();
        img.onerror = function () {
          reject(new Error("Invalid image file."));
        };
        img.onload = function () {
          let width = img.naturalWidth || img.width;
          let height = img.naturalHeight || img.height;
          if (width > maxDim || height > maxDim) {
            if (width >= height) {
              height = Math.round((height * maxDim) / width);
              width = maxDim;
            } else {
              width = Math.round((width * maxDim) / height);
              height = maxDim;
            }
          }
          const canvas = document.createElement("canvas");
          canvas.width = width;
          canvas.height = height;
          const ctx = canvas.getContext("2d");
          if (!ctx) {
            resolve(file);
            return;
          }
          ctx.drawImage(img, 0, 0, width, height);
          canvas.toBlob(
            function (blob) {
              if (!blob) {
                resolve(file);
                return;
              }
              const baseName = file.name.replace(/\.[^.]+$/, "") || "upload";
              resolve(
                new File([blob], baseName + ".jpg", {
                  type: "image/jpeg",
                  lastModified: Date.now(),
                })
              );
            },
            "image/jpeg",
            quality
          );
        };
        img.src = evt.target.result;
      };
      reader.readAsDataURL(file);
    });
  }

  async function handleSelectedPhoto(file) {
    if (!photoInput || !previewImg || !previewContainer) {
      return;
    }
    if (photoError) {
      photoError.textContent = "";
    }
    photoInput.removeAttribute("aria-invalid");
    if (!file) {
      previewContainer.hidden = true;
      previewImg.removeAttribute("src");
      return;
    }

    const maxMb = Number(photoInput.getAttribute("data-max-upload-mb") || "5");
    const maxBytes = maxMb * 1024 * 1024;
    const allowed = ["image/jpeg", "image/png", "image/webp"];
    if (!allowed.includes(file.type)) {
      if (photoError) {
        photoError.textContent = "Please choose a JPEG, PNG, or WebP image.";
      }
      photoInput.setAttribute("aria-invalid", "true");
      previewContainer.hidden = true;
      announce("Invalid image type selected.");
      return;
    }

    let readyFile = file;
    try {
      readyFile = await resizeImageForUpload(file, 1600, 0.85);
      if (typeof DataTransfer !== "undefined" && readyFile !== file) {
        const dt = new DataTransfer();
        dt.items.add(readyFile);
        photoInput.files = dt.files;
      }
    } catch {
      readyFile = file;
    }

    if (readyFile.size > maxBytes) {
      if (photoError) {
        photoError.textContent = "Image must be " + maxMb + " MB or smaller.";
      }
      photoInput.setAttribute("aria-invalid", "true");
      previewContainer.hidden = true;
      announce("Selected image exceeds the " + maxMb + " MB size limit.");
      return;
    }

    const previewReader = new FileReader();
    previewReader.onload = function (evt) {
      if (evt.target && typeof evt.target.result === "string") {
        previewImg.src = evt.target.result;
        previewContainer.hidden = false;
        announce("Image resized and preview ready.");
      }
    };
    previewReader.readAsDataURL(readyFile);
  }

  if (photoInput) {
    photoInput.addEventListener("change", function () {
      const file = photoInput.files && photoInput.files[0];
      handleSelectedPhoto(file);
    });
  }

  if (dropzone && photoInput) {
    dropzone.addEventListener("keydown", function (evt) {
      if (evt.key === "Enter" || evt.key === " ") {
        evt.preventDefault();
        photoInput.click();
      }
    });
    dropzone.addEventListener("click", function (evt) {
      if (evt.target !== photoInput) {
        photoInput.click();
      }
    });
    dropzone.addEventListener("dragover", function (evt) {
      evt.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone.addEventListener("dragleave", function () {
      dropzone.classList.remove("drag-over");
    });
    dropzone.addEventListener("drop", function (evt) {
      evt.preventDefault();
      dropzone.classList.remove("drag-over");
      const file = evt.dataTransfer && evt.dataTransfer.files && evt.dataTransfer.files[0];
      if (file && typeof DataTransfer !== "undefined") {
        const dt = new DataTransfer();
        dt.items.add(file);
        photoInput.files = dt.files;
        handleSelectedPhoto(file);
      }
    });
  }

  // 9. Report Form Validation (shake on error) + Step-by-Step Agent Progress
  const reportForm = document.getElementById("report-form");
  if (reportForm) {
    reportForm.addEventListener("submit", function (event) {
      let hasError = false;
      const desc = document.getElementById("description");
      const descErr = document.getElementById("description-error");
      if (desc && descErr) {
        descErr.textContent = "";
        desc.removeAttribute("aria-invalid");
        if (desc.value.trim().length < 10) {
          descErr.textContent = "Description must be at least 10 characters.";
          desc.setAttribute("aria-invalid", "true");
          desc.classList.add("field-shake");
          hasError = true;
        }
      }

      const ts = document.getElementById("event_timestamp");
      const tsErr = document.getElementById("event_timestamp-error");
      if (ts && tsErr) {
        tsErr.textContent = "";
        ts.removeAttribute("aria-invalid");
        if (!ts.value) {
          tsErr.textContent = "Please enter the date and time.";
          ts.setAttribute("aria-invalid", "true");
          ts.classList.add("field-shake");
          hasError = true;
        } else if (new Date(ts.value).getTime() > Date.now() + 60000) {
          tsErr.textContent = "Date and time cannot be in the future.";
          ts.setAttribute("aria-invalid", "true");
          ts.classList.add("field-shake");
          hasError = true;
        }
      }

      if (hasError) {
        event.preventDefault();
        announce("Please fix the highlighted form errors before submitting.");
        return;
      }

      const progressPanel = document.getElementById("submit-agent-progress");
      if (progressPanel) {
        progressPanel.hidden = false;
        const steps = Array.from(progressPanel.querySelectorAll("[data-progress-step]"));
        steps.forEach(function (step, idx) {
          window.setTimeout(function () {
            step.classList.add("step-done");
          }, idx * 280);
        });
      }
      announce("Submitting report to Intake and Matching agents.");
    });
  }

  // 10. Claim Question Card Stack (progressive enhancement; degrades to all 3 visible)
  (function initQuestionStack() {
    const form = document.querySelector("[data-question-stack]");
    if (!form) {
      return;
    }
    const cards = Array.from(form.querySelectorAll("[data-stack-index]"));
    const progress = document.getElementById("stack-progress");
    const counter = document.getElementById("stack-counter");
    const controls = document.getElementById("stack-controls");
    const noJsRow = document.getElementById("nojs-submit-row");
    const prevBtn = document.getElementById("stack-prev");
    const nextBtn = document.getElementById("stack-next");
    const submitBtn = document.getElementById("stack-submit");
    if (cards.length !== 3 || !progress || !controls || !prevBtn || !nextBtn || !submitBtn) {
      return;
    }

    let currentIdx = 0;
    progress.hidden = false;
    controls.hidden = false;
    if (noJsRow) {
      noJsRow.hidden = true;
    }

    function renderStack() {
      cards.forEach(function (card, idx) {
        card.hidden = idx !== currentIdx;
      });
      if (counter) {
        counter.textContent = (currentIdx + 1) + " / " + cards.length;
      }
      prevBtn.disabled = currentIdx === 0;
      nextBtn.hidden = currentIdx === cards.length - 1;
      submitBtn.hidden = currentIdx !== cards.length - 1;
    }

    nextBtn.addEventListener("click", function () {
      const activeInput = cards[currentIdx].querySelector("input");
      const errSpan = cards[currentIdx].querySelector(".field-error");
      if (activeInput && !activeInput.value.trim()) {
        activeInput.setAttribute("aria-invalid", "true");
        if (errSpan) {
          errSpan.textContent = "Please answer this verification question before continuing.";
        }
        activeInput.focus();
        return;
      }
      if (activeInput) {
        activeInput.removeAttribute("aria-invalid");
      }
      if (errSpan) {
        errSpan.textContent = "";
      }
      if (currentIdx < cards.length - 1) {
        currentIdx += 1;
        renderStack();
        const nextInput = cards[currentIdx].querySelector("input");
        if (nextInput) {
          nextInput.focus();
        }
      }
    });

    prevBtn.addEventListener("click", function () {
      if (currentIdx > 0) {
        currentIdx -= 1;
        renderStack();
      }
    });

    renderStack();
  })();

  // 11. Short Light Confetti Burst on Verified Shield (< 1.5s, cleaned up)
  (function initVerifiedConfetti() {
    const canvas = document.getElementById("verify-confetti");
    if (!canvas || isReducedMotion()) {
      return;
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      return;
    }
    canvas.width = canvas.offsetWidth || 320;
    canvas.height = canvas.offsetHeight || 160;
    const colors = ["#ff4500", "#22d3ee", "#34d399", "#f5f5f5"];
    const pieces = Array.from({ length: 28 }, function (_, i) {
      return {
        x: canvas.width / 2,
        y: 36,
        vx: (Math.random() - 0.5) * 6,
        vy: Math.random() * -4 - 1,
        size: 4 + (i % 4),
        color: colors[i % colors.length],
        alpha: 1,
      };
    });

    const start = performance.now();
    function frame(now) {
      const elapsed = now - start;
      if (elapsed > 1400 || document.hidden) {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        return;
      }
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      pieces.forEach(function (p) {
        p.x += p.vx;
        p.y += p.vy;
        p.vy += 0.16;
        p.alpha = Math.max(0, 1 - elapsed / 1400);
        ctx.globalAlpha = p.alpha;
        ctx.fillStyle = p.color;
        ctx.fillRect(p.x, p.y, p.size, p.size * 0.7);
      });
      window.requestAnimationFrame(frame);
    }
    window.requestAnimationFrame(frame);
  })();

  // 12. Flip-board Char Indexes + Copy Buttons + Browse Tilt/Filter
  document.querySelectorAll("[data-flip-code] .flip-char").forEach(function (ch, idx) {
    ch.style.setProperty("--char-idx", String(idx));
  });

  const copyMgmtBtn = document.getElementById("copy-management-link");
  if (copyMgmtBtn) {
    copyMgmtBtn.addEventListener("click", async function () {
      const targetEl = document.getElementById(copyMgmtBtn.getAttribute("data-copy-target") || "");
      const value = targetEl && targetEl.textContent ? targetEl.textContent.trim() : "";
      if (!value) {
        return;
      }
      try {
        await navigator.clipboard.writeText(value);
        copyMgmtBtn.textContent = "Copied!";
        showToast("Management link copied");
        announce("Private management link copied to clipboard.");
      } catch {
        announce("Copy failed. Please copy the link manually.");
      }
    });
  }

  const copyPickupBtn = document.getElementById("copy-pickup-code");
  if (copyPickupBtn) {
    copyPickupBtn.addEventListener("click", async function () {
      const code = copyPickupBtn.getAttribute("data-copy-code") || "";
      if (!code) {
        return;
      }
      try {
        await navigator.clipboard.writeText(code);
        copyPickupBtn.textContent = "Copied!";
        showToast("Pickup code copied");
        announce("Pickup code copied to clipboard.");
      } catch {
        announce("Copy failed. Please copy the pickup code manually.");
      }
    });
  }

  const browseForm = document.getElementById("browse-filter-form");
  const browseGrid = document.getElementById("browse-grid");
  if (browseForm && browseGrid && !isReducedMotion()) {
    browseForm.addEventListener("submit", function () {
      browseGrid.classList.add("is-filtering");
    });
  }

  if (pointerFineQuery.matches && !isReducedMotion()) {
    document.querySelectorAll(".tilt-card").forEach(function (card) {
      let rafId = 0;
      let rx = 0;
      let ry = 0;
      card.addEventListener(
        "pointermove",
        function (evt) {
          if (document.hidden) {
            return;
          }
          const rect = card.getBoundingClientRect();
          const px = (evt.clientX - rect.left) / rect.width - 0.5;
          const py = (evt.clientY - rect.top) / rect.height - 0.5;
          ry = Math.max(-4, Math.min(4, px * 6));
          rx = Math.max(-4, Math.min(4, -py * 6));
          if (!rafId) {
            rafId = window.requestAnimationFrame(function () {
              card.style.transform =
                "perspective(700px) rotateX(" + rx.toFixed(2) + "deg) rotateY(" + ry.toFixed(2) + "deg)";
              rafId = 0;
            });
          }
        },
        { passive: true }
      );
      card.addEventListener("pointerleave", function () {
        card.style.transform = "";
      });
    });
  }
})();

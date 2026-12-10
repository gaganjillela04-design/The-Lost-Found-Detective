/* Progressive-enhancement interactions for The Lost & Found Detective */

(function () {
  "use strict";

  function announce(message) {
    const live = document.getElementById("live-status");
    if (live) {
      live.textContent = message;
    }
  }

  // Photo upload resize (max 1600 px, JPEG 0.85) + preview + accessible validation
  const photoInput = document.getElementById("photo");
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
              const resizedFile = new File([blob], baseName + ".jpg", {
                type: "image/jpeg",
                lastModified: Date.now(),
              });
              resolve(resizedFile);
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

  if (photoInput && previewImg && previewContainer) {
    photoInput.addEventListener("change", async function () {
      if (photoError) {
        photoError.textContent = "";
      }
      photoInput.removeAttribute("aria-invalid");

      const file = photoInput.files && photoInput.files[0];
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
    });
  }

  // Report submission form accessibility & timestamp guard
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
          hasError = true;
        } else if (new Date(ts.value).getTime() > Date.now() + 60000) {
          tsErr.textContent = "Date and time cannot be in the future.";
          ts.setAttribute("aria-invalid", "true");
          hasError = true;
        }
      }

      if (hasError) {
        event.preventDefault();
        announce("Please fix the highlighted form errors before submitting.");
      } else {
        announce("Submitting report to Intake and Matching agents...");
      }
    });
  }

  // Copy private management link button
  const copyBtn = document.getElementById("copy-management-link");
  if (copyBtn) {
    copyBtn.addEventListener("click", async function () {
      const targetId = copyBtn.getAttribute("data-copy-target");
      const targetEl = targetId ? document.getElementById(targetId) : null;
      if (!targetEl) {
        return;
      }
      const value = targetEl.textContent ? targetEl.textContent.trim() : "";
      if (!value) {
        return;
      }
      try {
        await navigator.clipboard.writeText(value);
        copyBtn.textContent = "Copied!";
        announce("Private management link copied to clipboard.");
      } catch {
        announce("Copy failed. Please select and copy the link manually.");
      }
    });
  }
})();

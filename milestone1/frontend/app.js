"use strict";

const pageName = document.body.dataset.page;
const MAX_FILE_SIZE = 50 * 1024 * 1024;
const IMAGE_EXTENSIONS = new Set(["jpg", "jpeg", "png", "webp"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "avi"]);
const APPLICATION_NAVIGATION = [
    { key: "dashboard", label: "Dashboard", href: "/", icon: "<rect x='3' y='3' width='7' height='7' rx='1'/><rect x='14' y='3' width='7' height='5' rx='1'/><rect x='14' y='11' width='7' height='10' rx='1'/><rect x='3' y='13' width='7' height='8' rx='1'/>" },
    { key: "ppe-monitoring", label: "PPE Monitoring", href: "/workflow", icon: "<path d='M12 3 20 6v5c0 5-3.4 8.3-8 10-4.6-1.7-8-5-8-10V6l8-3Z'/><path d='m9 12 2 2 4-4'/>" },
    { key: "violations", label: "Violation Monitoring", href: "/violations", icon: "<path d='M12 9v4M12 17h.01M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z'/>" },
    { key: "safety-assistant", label: "Safety Assistant", href: "/safety-assistant", icon: "<path d='M12 3 4 6v5c0 5 3.4 8.5 8 10 4.6-1.5 8-5 8-10V6l-8-3Z'/><path d='M8 12h8M12 8v8'/>" },
    { key: "upload", label: "Upload Media", href: "/upload", icon: "<path d='M12 16V4'/><path d='m7 9 5-5 5 5'/><path d='M4 16v4h16v-4'/>" },
    { key: "reports", label: "Reports", href: "/reports.html", icon: "<path d='M7 3h7l5 5v13H7z'/><path d='M14 3v6h6M10 13h6M10 17h6'/>" },
    { key: "analytics", label: "Analytics", href: "/analytics", icon: "<path d='M4 19V9M10 19V5M16 19v-7M22 19H2'/>" },
    { key: "documents", label: "Document Intelligence", href: "/documents#document-intelligence", icon: "<path d='M7 3h7l5 5v13H7z'/><path d='M14 3v6h6M10 13h6M10 17h6'/>" },
    { key: "repositories", label: "Document Repositories", href: "/documents#repositories", icon: "<path d='M3 7h7l2 2h9v10H3z'/><path d='M3 7V5h7l2 2'/>" },
    { key: "knowledge", label: "Knowledge Base", href: "/knowledge", icon: "<circle cx='10.5' cy='10.5' r='6.5'/><path d='m16 16 5 5M8 10h5M8 13h3'/>" },
    { key: "settings", label: "Settings", href: "/settings.html", icon: "<circle cx='12' cy='12' r='3'/><path d='m19.4 15 .1.1 1.4 1.1-1.4 2.4-1.7-.7a8 8 0 0 1-1.7 1l-.3 1.8h-2.8l-.3-1.8a8 8 0 0 1-1.7-1l-1.7.7-1.4-2.4L5.3 15a8 8 0 0 1 0-2l-1.4-1.1 1.4-2.4 1.7.7a8 8 0 0 1 1.7-1L9 7.4h2.8l.3 1.8a8 8 0 0 1 1.7 1l1.7-.7 1.4 2.4-1.4 1.1a8 8 0 0 1-.1 2Z'/>" },
];

let selectedFile = null;
let previewUrl = null;
let uploadInProgress = false;
const authenticatedMediaUrls = new Map();

function formatSize(bytes) {
    const megabytes = bytes / (1024 * 1024);
    return megabytes < 0.01 ? "< 0.01 MB" : `${megabytes.toFixed(2)} MB`;
}

function formatDate(value) {
    if (!value) return "Not available";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function makeElement(tagName, className, text) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
}

function getActiveNavigationKey() {
    if (pageName === "home") return "dashboard";
    if (pageName === "workflow") return "ppe-monitoring";
    if (pageName === "violations") return "violations";
    if (pageName === "documents") return window.location.hash === "#repositories" ? "repositories" : "documents";
    if (pageName === "analysis-detail" || pageName === "results") return "reports";
    return pageName;
}

function setActiveNavigation(activePage = getActiveNavigationKey(), revealActive = true) {
    let activeLink = null;
    document.querySelectorAll("[data-route]").forEach((link) => {
        const active = link.dataset.route === activePage;
        link.classList.toggle("active", active);
        if (active) {
            link.setAttribute("aria-current", "page");
            activeLink = link;
        }
        else link.removeAttribute("aria-current");
    });
    const currentPage = document.querySelector(".topbar-crumb strong");
    const activeItem = APPLICATION_NAVIGATION.find((item) => item.key === activePage);
    if (currentPage && activeItem) currentPage.textContent = activeItem.label;
    if (revealActive && activeLink) {
        const navigation = activeLink.closest(".primary-nav");
        const navigationRect = navigation.getBoundingClientRect();
        const linkRect = activeLink.getBoundingClientRect();
        const horizontalOverflow = navigation.scrollWidth > navigation.clientWidth;
        if (horizontalOverflow && (linkRect.left < navigationRect.left || linkRect.right > navigationRect.right)) {
            navigation.scrollTo({ left: navigation.scrollLeft + linkRect.left - navigationRect.left, behavior: "smooth" });
        } else if (linkRect.top < navigationRect.top || linkRect.bottom > navigationRect.bottom) {
            navigation.scrollTo({ top: navigation.scrollTop + linkRect.top - navigationRect.top, behavior: "smooth" });
        }
    }
}

function initDocumentSectionNavigation() {
    if (pageName !== "documents") return;
    const sections = [
        { key: "documents", element: document.getElementById("document-intelligence") },
        { key: "repositories", element: document.getElementById("repositories") },
    ].filter((section) => section.element);
    if (!sections.length) return;
    let activeSectionKey = window.location.hash === "#repositories" ? "repositories" : "documents";
    let programmaticScrollTarget = null;
    let scrollSettleTimer = null;

    const scrollToSection = (key) => {
        const section = sections.find((item) => item.key === key);
        if (!section) return;
        activeSectionKey = key;
        const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        programmaticScrollTarget = key;
        window.clearTimeout(scrollSettleTimer);
        section.element.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
        history.replaceState(null, "", `${window.location.pathname}#${section.element.id}`);
        setActiveNavigation(key, true);
        scrollSettleTimer = window.setTimeout(() => {
            programmaticScrollTarget = null;
            updateSection();
        }, reduceMotion ? 0 : 700);
    };

    document.querySelector(".primary-nav")?.addEventListener("click", (event) => {
        const link = event.target.closest("a[data-route]");
        if (!link || !["documents", "repositories"].includes(link.dataset.route)) return;
        const targetPath = new URL(link.href, window.location.href).pathname.replace(/\.html$/, "");
        const currentPath = window.location.pathname.replace(/\.html$/, "");
        if (targetPath !== currentPath) return;
        event.preventDefault();
        scrollToSection(link.dataset.route);
    });

    let scheduled = false;
    const updateSection = () => {
        if (programmaticScrollTarget) return;
        if (scheduled) return;
        scheduled = true;
        window.requestAnimationFrame(() => {
            scheduled = false;
            const activationLine = window.innerHeight * 0.5;
            const passedSections = sections.filter((section) => section.element.getBoundingClientRect().top <= activationLine);
            const activeSection = passedSections[passedSections.length - 1] || sections[0];
            if (activeSectionKey !== activeSection.key) {
                activeSectionKey = activeSection.key;
                history.replaceState(null, "", `${window.location.pathname}#${activeSection.element.id}`);
                setActiveNavigation(activeSection.key, true);
            }
        });
    };
    window.addEventListener("scroll", updateSection, { passive: true });
    window.addEventListener("resize", updateSection, { passive: true });
    window.addEventListener("hashchange", updateSection);
    const resumeTracking = (event) => {
        if (!programmaticScrollTarget) return;
        if (event.type === "keydown" && !["ArrowDown", "ArrowUp", "PageDown", "PageUp", "Home", "End"].includes(event.key)) return;
        if (event.target?.closest?.("input, select, textarea, [contenteditable='true']")) return;
        programmaticScrollTarget = null;
        window.clearTimeout(scrollSettleTimer);
        updateSection();
    };
    window.addEventListener("wheel", resumeTracking, { passive: true });
    window.addEventListener("touchstart", resumeTracking, { passive: true });
    window.addEventListener("keydown", resumeTracking);

    const initialKey = window.location.hash === "#repositories" ? "repositories" : "documents";
    if (window.location.hash) scrollToSection(initialKey);
    else updateSection();
}

function initApplicationShell() {
    const navigation = document.querySelector(".primary-nav");
    const pageMain = document.querySelector(".page-main");
    const profile = VigilantAuth.getUserProfile() || {};
    if (navigation) {
        navigation.replaceChildren(...APPLICATION_NAVIGATION.map((item) => {
            const link = document.createElement("a");
            link.href = item.href;
            link.dataset.route = item.key;
            const icon = document.createElement("span");
            icon.className = "nav-icon";
            icon.setAttribute("aria-hidden", "true");
            icon.innerHTML = `<svg viewBox="0 0 24 24">${item.icon}</svg>`;
            const label = document.createElement("span");
            label.textContent = item.label;
            link.append(icon, label);
            return link;
        }));
    }
    if (!pageMain || pageMain.querySelector(".topbar")) return;

    const activePage = getActiveNavigationKey();
    const pageLabel = APPLICATION_NAVIGATION.find((item) => item.key === activePage)?.label || "Workspace";
    const topbar = document.createElement("div");
    topbar.className = "topbar";
    const crumb = document.createElement("div");
    crumb.className = "topbar-crumb";
    const productMark = document.createElement("span");
    productMark.className = "topbar-brand-mark";
    productMark.textContent = "V";
    const productName = document.createElement("span");
    productName.textContent = "VigilantAI / ";
    const currentPage = document.createElement("strong");
    currentPage.textContent = pageLabel;
    crumb.append(productMark, productName, currentPage);
    const user = document.createElement("div");
    user.className = "topbar-user";
    const avatar = document.createElement("span");
    avatar.className = "topbar-avatar";
    if (profile.picture) {
        const image = document.createElement("img");
        image.src = profile.picture;
        image.alt = "";
        avatar.append(image);
    } else {
        avatar.textContent = (profile.name || profile.email || "U").slice(0, 1).toUpperCase();
    }
    const userCopy = document.createElement("span");
    userCopy.className = "topbar-user-copy";
    const name = document.createElement("strong");
    name.textContent = profile.name || profile.email || "Signed-in user";
    const role = document.createElement("span");
    role.textContent = profile.role === "admin" ? "Administrator" : "Workspace member";
    userCopy.append(name, role);
    user.append(avatar, userCopy);
    topbar.append(crumb, user);
    pageMain.prepend(topbar);
}

async function requestJson(url, options = {}) {
    const { timeoutMs, ...fetchOptions } = options;
    let response;
    let timeoutId;
    const requestController = Number.isFinite(timeoutMs) && timeoutMs > 0 ? new AbortController() : null;
    try {
        const request = VigilantAuth.authorizedFetch(url, {
            ...fetchOptions,
            ...(requestController ? { signal: requestController.signal } : {}),
        });
        if (Number.isFinite(timeoutMs) && timeoutMs > 0) {
            response = await Promise.race([
                request,
                new Promise((_, reject) => {
                    timeoutId = window.setTimeout(() => {
                        requestController?.abort();
                        const timeoutError = new Error("The request took too long. Check the server connection and retry.");
                        timeoutError.name = "TimeoutError";
                        reject(timeoutError);
                    }, timeoutMs);
                }),
            ]);
        } else {
            response = await request;
        }
    } catch (error) {
        if (error.name === "TimeoutError") throw error;
        if (error.name === "AuthenticationError") throw error;
        throw new Error("The API could not be reached. Check that the FastAPI server is running.");
    } finally {
        if (timeoutId) window.clearTimeout(timeoutId);
    }

    if (!response.ok) throw await responseError(response);
    const responseText = await response.text();
    try {
        return JSON.parse(responseText);
    } catch {
        throw new Error("The server returned an invalid response.");
    }
}

async function responseError(response) {
    let payload = {};
    try {
        payload = await response.clone().json();
    } catch {
        const text = await response.text().catch(() => "");
        if (text) payload.detail = text.slice(0, 200);
    }
    const detail = payload.detail;
    const fallback = response.status === 401
        ? "Your sign-in could not be verified. Sign in again and retry."
        : response.status === 403
            ? "You do not have permission to access this resource."
            : "The request could not be completed.";
    const message = typeof detail === "string"
        ? detail
        : detail?.message || payload.message || fallback;
    const error = new Error(message);
    error.payload = typeof detail === "object" ? detail : payload;
    error.status = response.status;
    return error;
}

function policyRequestErrorMessage(error) {
    if (error.status === 400) return error.message || "The image or analysis options were rejected. Check the form and retry.";
    if (error.status === 401) return "Your sign-in could not be verified. Sign in again, then retry the analysis.";
    if (error.status === 422) {
        const details = Array.isArray(error.payload) ? error.payload : [];
        const messages = details.map((item) => {
            const field = Array.isArray(item.loc) ? item.loc.at(-1) : null;
            return `${field ? `${field}: ` : ""}${item.msg || "Invalid value"}`;
        });
        return messages.length
            ? `The request did not match the analysis form: ${messages.join("; ")}`
            : "The request did not match the analysis form. Check the image and optional fields.";
    }
    if (error.status === 502) {
        return error.message || "AI generation failed. No completed analysis was returned; retry when the service is available.";
    }
    return error.message || "The analysis request failed. Please retry.";
}

async function fetchAuthenticatedBlob(url) {
    const response = await VigilantAuth.authorizedFetch(url);
    if (!response.ok) throw await responseError(response);
    return response.blob();
}

async function loadAuthenticatedMedia(element, url) {
    const blob = await fetchAuthenticatedBlob(url);
    const objectUrl = URL.createObjectURL(blob);
    if (!element.isConnected) {
        URL.revokeObjectURL(objectUrl);
        return null;
    }
    const previousUrl = authenticatedMediaUrls.get(element);
    if (previousUrl) URL.revokeObjectURL(previousUrl);
    authenticatedMediaUrls.set(element, objectUrl);
    element.src = objectUrl;
    if (element instanceof HTMLVideoElement) element.load();
    return objectUrl;
}

function downloadAuthenticatedMedia(element, filename) {
    const objectUrl = authenticatedMediaUrls.get(element);
    if (!objectUrl) return false;
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename || "annotated-media";
    link.hidden = true;
    document.body.appendChild(link);
    link.click();
    link.remove();
    return true;
}

function revokeDetachedMediaUrls() {
    for (const [element, objectUrl] of authenticatedMediaUrls) {
        if (!element.isConnected) {
            URL.revokeObjectURL(objectUrl);
            authenticatedMediaUrls.delete(element);
        }
    }
}

window.addEventListener("pagehide", () => {
    for (const objectUrl of authenticatedMediaUrls.values()) URL.revokeObjectURL(objectUrl);
    authenticatedMediaUrls.clear();
});

async function refreshSystemStatus() {
    const statusPill = document.getElementById("systemStatus");
    const railStatus = document.getElementById("railStatus");
    try {
        const data = await requestJson("/api/health");
        const available = Boolean(data.detection?.available);
        const state = data.detection?.state || (available ? "ready" : "unavailable");
        const label = state === "ready" ? "PPE model ready"
            : state === "loading" ? "PPE model loading"
                : state === "error" ? "PPE model error"
                    : data.detection?.configured ? "Model loads on analysis" : "PPE detection unavailable";
        if (statusPill) {
            statusPill.textContent = label;
            statusPill.dataset.state = available ? "available" : state;
        }
        if (railStatus) railStatus.textContent = available ? "Model ready" : state === "loading" ? "Model loading" : state === "error" ? "Model error" : data.detection?.configured ? "Model loads on analysis" : "Model unavailable";

        const homeModelState = document.getElementById("homeModelState");
        if (homeModelState) homeModelState.textContent = available ? "Ready" : state === "loading" ? "Loading" : state === "error" ? "Error" : data.detection?.configured ? "Loads on analysis" : "Unavailable";

        const analysisAvailability = document.getElementById("analysisAvailability");
        const analysisExplanation = document.getElementById("analysisExplanation");
        if (analysisAvailability) {
            analysisAvailability.textContent = available ? "Model available" : state === "loading" ? "Model loading" : state === "error" ? "Model error" : data.detection?.configured ? "Model will load for analysis" : "Detection unavailable";
        }
        if (analysisExplanation) {
            analysisExplanation.textContent = data.detection?.message || "No model status is available.";
        }

        const inferenceStatus = document.getElementById("inferenceStatus");
        const inferenceTag = document.getElementById("inferenceTag");
        if (inferenceStatus) inferenceStatus.textContent = data.detection?.message || "Model status unavailable.";
        if (inferenceTag) {
            inferenceTag.textContent = available ? "Ready" : state === "loading" ? "Loading" : state === "error" ? "Error" : data.detection?.configured ? "Loads on analysis" : "Unavailable";
            inferenceTag.className = `state-tag ${available ? "state-available" : "state-unavailable"}`;
        }
    } catch (error) {
        if (statusPill) {
            statusPill.textContent = "API unavailable";
            statusPill.dataset.state = "unavailable";
        }
        if (railStatus) railStatus.textContent = "API unavailable";
        const explanation = document.getElementById("analysisExplanation");
        if (explanation) explanation.textContent = error.message;
    }
}

function setNotice(element, text, isError = false) {
    if (!element) return;
    element.textContent = text;
    element.hidden = !text;
    element.classList.toggle("error", isError);
}

async function downloadPdfReport(analysisId, triggerButton, errorElementId) {
    if (!analysisId) return;
    const errorEl = errorElementId ? document.getElementById(errorElementId) : null;
    if (errorEl) setNotice(errorEl, "", false);

    const originalChildren = triggerButton
        ? Array.from(triggerButton.childNodes).map((node) => node.cloneNode(true))
        : [];
    if (triggerButton) {
        triggerButton.disabled = true;
        triggerButton.replaceChildren(document.createTextNode("Generating PDF..."));
    }

    try {
        const response = await VigilantAuth.authorizedFetch(`/api/analyses/${encodeURIComponent(analysisId)}/report.pdf`);
        if (!response.ok) {
            let errorDetail = `Failed to generate PDF report (HTTP ${response.status}).`;
            try {
                const errData = await response.json();
                if (errData && errData.detail) {
                    errorDetail = errData.detail;
                }
            } catch (_) {
                const text = await response.text();
                if (text && text.length < 200) errorDetail = text;
            }
            throw new Error(errorDetail);
        }

        let downloadFilename = `VigilantAI_Report_${analysisId}.pdf`;
        const disposition = response.headers.get("Content-Disposition");
        if (disposition) {
            const filenameMatch = disposition.match(/filename\*?=(?:UTF-8'')?["']?([^"';]+)["']?/i);
            if (filenameMatch && filenameMatch[1]) {
                downloadFilename = decodeURIComponent(filenameMatch[1].trim());
            }
        }

        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.style.display = "none";
        link.href = url;
        link.download = downloadFilename;
        document.body.appendChild(link);
        link.click();
        setTimeout(() => {
            if (link.parentNode) link.parentNode.removeChild(link);
            window.URL.revokeObjectURL(url);
        }, 300);
    } catch (error) {
        if (errorEl) {
            setNotice(errorEl, `Could not download PDF report: ${error.message}`, true);
        }
    } finally {
        if (triggerButton) {
            triggerButton.disabled = false;
            triggerButton.replaceChildren(...originalChildren);
        }
    }
}

async function downloadOriginalAnalysisMedia(analysisId, filename, triggerButton) {
    const notice = document.getElementById("resultsNotice");
    setNotice(notice, "");
    const originalText = triggerButton.textContent;
    triggerButton.disabled = true;
    triggerButton.textContent = "Downloading…";
    let objectUrl = null;
    try {
        const response = await VigilantAuth.authorizedFetch(
            `/api/results/${encodeURIComponent(analysisId)}/original`,
        );
        if (!response.ok) throw await responseError(response);
        objectUrl = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = filename || "original-media";
        link.hidden = true;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (error) {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        setNotice(notice, `Could not download original media: ${error.message}`, true);
    } finally {
        triggerButton.disabled = false;
        triggerButton.textContent = originalText;
    }
}

async function downloadWorkplaceSummaryPdf(triggerButton) {
    const notice = document.getElementById("summaryReportNotice");
    setNotice(notice, "");
    if (!triggerButton) return;
    const originalChildren = Array.from(triggerButton.childNodes).map((node) => node.cloneNode(true));
    triggerButton.disabled = true;
    triggerButton.textContent = "Generating summary PDF…";
    try {
        const response = await VigilantAuth.authorizedFetch("/api/reports/workplace-summary.pdf");
        if (!response.ok) throw await responseError(response);
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = "VigilantAI_Workplace_Safety_Summary.pdf";
        link.hidden = true;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => window.URL.revokeObjectURL(url), 300);
    } catch (error) {
        setNotice(notice, `Could not download workplace summary: ${error.message}`, true);
    } finally {
        triggerButton.disabled = false;
        triggerButton.replaceChildren(...originalChildren);
    }
}

function initHomePage() {
    document.getElementById("refreshDashboard")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        button.textContent = "Refreshing…";
        await Promise.allSettled([loadDashboardMetrics(), loadLatestSavedAnalysis()]);
        button.disabled = false;
        button.textContent = "Refresh data";
    });
    const heroPhoto = document.getElementById("heroPhoto");
    if (heroPhoto) {
        heroPhoto.addEventListener("error", () => {
            heroPhoto.closest(".hero-scene")?.classList.add("hero-no-image");
            heroPhoto.hidden = true;
        }, { once: true });
    }

    const tableBody = document.getElementById("recentActivity");
    const emptyState = document.getElementById("recentEmpty");
    const table = document.querySelector(".activity-panel .table-wrap");
    loadLatestSavedAnalysis();
    loadDashboardMetrics();
    window.addEventListener("vigilantai-violation-resolution-updated", loadDashboardMetrics);
    window.addEventListener("focus", loadDashboardMetrics);
    window.addEventListener("storage", (event) => {
        if (["vigilantai-violation-resolution-updated", "vigilantai-analysis-updated"].includes(event.key)) loadDashboardMetrics();
    });
    if ("BroadcastChannel" in window) {
        const resolutionChannel = new BroadcastChannel("vigilantai-analytics");
        resolutionChannel.addEventListener("message", (event) => {
            if (["violation-resolution-updated", "analysis-saved"].includes(event.data?.type)) loadDashboardMetrics();
        });
    }
    if (!tableBody || !emptyState) return;

    requestJson("/api/results?limit=5")
        .then(({ items }) => {
            if (!items.length) {
                if (table) table.hidden = true;
                emptyState.hidden = false;
                return;
            }
            tableBody.replaceChildren(...items.map((record) => createActivityRow(record)));
        })
        .catch(() => {
            if (table) table.hidden = true;
            emptyState.hidden = false;
            emptyState.querySelector("strong").textContent = "Activity could not be loaded";
            emptyState.querySelector("p").textContent = "Check the API connection and refresh this page.";
        });
}

async function loadLatestSavedAnalysis() {
    const container = document.getElementById("latestAnalysisContent");
    if (!container) return;
    try {
        const { items = [] } = await requestJson("/api/results?status=completed&limit=1");
        const record = items.find((item) => item.status === "completed");
        if (!record) {
            container.replaceChildren(makeElement("p", "dashboard-latest-placeholder", "No completed PPE analyses have been saved yet."));
            return;
        }
        renderLatestSavedAnalysis(container, record);
    } catch (error) {
        container.replaceChildren(makeElement("p", "dashboard-latest-placeholder", `Latest saved analysis could not be loaded: ${error.message}`));
    }
}

function renderLatestSavedAnalysis(container, record) {
    const analysisHref = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
    const mediaUrl = `/api/results/${encodeURIComponent(record.analysis_id)}/annotated`;
    const mediaType = String(record.media_type || "").toLowerCase();
    const detections = Array.isArray(record.detections) ? record.detections : [];
    const counts = new Map();
    detections.forEach((detection) => {
        const name = String(detection.class_name || "unknown").trim().toLowerCase();
        counts.set(name, (counts.get(name) || 0) + 1);
    });
    const personDetections = counts.get("person") || 0;
    const ppeDetections = [...counts.entries()]
        .filter(([name]) => name !== "person" && name !== "none")
        .reduce((total, [, count]) => total + count, 0);
    const ppeClasses = {
        helmet: { label: "Helmet", icon: "helmet" },
        no_helmet: { label: "Missing helmet signal", icon: "helmet" },
        vest: { label: "Vest", icon: "shield" },
        gloves: { label: "Gloves", icon: "gloves" },
        no_gloves: { label: "Missing gloves signal", icon: "gloves" },
        boots: { label: "Safety footwear", icon: "footwear" },
        no_boots: { label: "Missing footwear signal", icon: "footwear" },
        goggles: { label: "Eye protection", icon: "glasses" },
        no_goggle: { label: "Missing eye-protection signal", icon: "glasses" },
    };
    const iconPaths = {
        helmet: "<path d='M2 18a1 1 0 0 0 1 1h18a1 1 0 0 0 1-1v-2a2 2 0 0 0-2-2h-1a7 7 0 0 0-14 0H4a2 2 0 0 0-2 2z'/><path d='M12 8v7M5 15h14'/>",
        shield: "<path d='M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z'/><path d='m9 12 2 2 4-4'/>",
        gloves: "<path d='M8 13V5a2 2 0 0 1 4 0v6-8a2 2 0 0 1 4 0v8-6a2 2 0 0 1 4 0v9a8 8 0 0 1-8 8h-1a7 7 0 0 1-6-3l-3-5a2 2 0 0 1 3-2l3 3'/>",
        footwear: "<ellipse cx='8' cy='6' rx='2.5' ry='4' transform='rotate(-15 8 6)'/><ellipse cx='16' cy='18' rx='2.5' ry='4' transform='rotate(-15 16 18)'/>",
        glasses: "<circle cx='6' cy='15' r='4'/><circle cx='18' cy='15' r='4'/><path d='M10 15h4M2 15l-1-4h5m16 4 1-4h-5'/>",
    };

    const layout = makeElement("div", "dashboard-latest-layout");
    const preview = makeElement("div", "dashboard-latest-preview");
    if (record.annotated_filename) {
        const media = makeElement(mediaType === "video" ? "video" : "img", "dashboard-latest-media");
        if (media instanceof HTMLVideoElement) {
            media.controls = true;
            media.preload = "metadata";
            media.playsInline = true;
            preview.append(media);
        } else {
            media.alt = `Annotated PPE analysis of ${record.original_filename || "saved media"}`;
            media.loading = "lazy";
            const previewLink = makeElement("a", "dashboard-latest-preview-link");
            previewLink.href = analysisHref;
            previewLink.setAttribute("aria-label", `View analysis of ${record.original_filename || "saved media"}`);
            previewLink.append(media);
            preview.append(previewLink);
        }
        loadAuthenticatedMedia(media, mediaUrl).catch((error) => {
            if (media.isConnected) preview.replaceChildren(makeElement("p", "dashboard-latest-placeholder", `Annotated preview unavailable: ${error.message}`));
            revokeDetachedMediaUrls();
        });
    } else {
        preview.append(makeElement("p", "dashboard-latest-placeholder", "Annotated preview is unavailable for this analysis."));
    }

    const details = makeElement("div", "dashboard-latest-details");
    details.append(
        makeElement("strong", "dashboard-latest-filename", record.original_filename || "Saved workplace media"),
        makeElement("span", "dashboard-latest-meta", `${mediaType ? mediaType.toUpperCase() : "MEDIA"} · ${formatDate(record.created_at)}`),
        makeElement("span", "dashboard-latest-counts", `${personDetections} person detections · ${ppeDetections} PPE detections${mediaType === "video" ? " · video detections may repeat people across frames" : ""}`),
    );

    const summary = document.createElement("ul");
    summary.className = "dashboard-latest-ppe-summary";
    const ppeEntries = [...counts.entries()].filter(([name]) => name !== "person" && name !== "none");
    if (ppeEntries.length) {
        ppeEntries.forEach(([name, count]) => {
            const category = ppeClasses[name] || { label: name.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase()), icon: "shield" };
            const row = document.createElement("li");
            const icon = document.createElement("span");
            icon.className = "dashboard-latest-ppe-icon";
            icon.setAttribute("aria-hidden", "true");
            icon.innerHTML = `<svg viewBox="0 0 24 24">${iconPaths[category.icon]}</svg>`;
            row.append(icon, document.createTextNode(`${category.label} ${count}`));
            summary.append(row);
        });
    } else {
        summary.append(makeElement("li", "dashboard-latest-meta", "No PPE detections saved"));
    }
    details.append(summary);

    const assessment = record.safety_assessment;
    const exceptions = Array.isArray(assessment?.violation_details) ? assessment.violation_details : [];
    let exceptionMessage = "PPE exception assessment unavailable";
    let exceptionClass = "dashboard-latest-exception dashboard-latest-exception-unavailable";
    if (exceptions.length) {
        exceptionMessage = `${exceptions.length} explicit PPE exception${exceptions.length === 1 ? "" : "s"} recorded`;
        exceptionClass = "dashboard-latest-exception dashboard-latest-exception-alert";
    } else if (assessment?.status === "completed") {
        exceptionMessage = "No explicit PPE exception recorded";
        exceptionClass = "dashboard-latest-exception";
    }
    details.append(makeElement("p", exceptionClass, exceptionMessage));

    const actions = makeElement("div", "dashboard-latest-actions");
    const viewButton = makeElement("a", "button button-primary button-small", "View analysis");
    viewButton.href = analysisHref;
    const reportButton = makeElement("button", "button button-muted button-small", "PDF report");
    reportButton.type = "button";
    reportButton.addEventListener("click", () => downloadPdfReport(record.analysis_id, reportButton, "latestAnalysisNotice"));
    actions.append(viewButton, reportButton);
    details.append(actions);
    layout.append(preview, details);
    container.replaceChildren(layout);
    revokeDetachedMediaUrls();
}

async function loadDashboardMetrics() {
    const [analyticsResult] = await Promise.allSettled([requestJson("/api/analytics")]);
    const analytics = analyticsResult.status === "fulfilled" ? analyticsResult.value : null;
    const values = {
        homeAnalyses: analytics?.completed_analyses,
        homeViolations: analytics?.confirmed_violation_count,
        homeNoViolation: analytics?.no_violation_analysis_count,
        homeNeedsReview: analytics?.needs_review_analysis_count,
        homePendingViolations: analytics?.pending_violation_count === undefined
            ? "Unavailable pending resolution"
            : `${analytics.pending_violation_count} pending resolution`,
        homeResolvedViolations: analytics?.resolution_tracking_available ? (analytics.resolved_violation_count ?? 0) : "Unavailable",
        homeCompliance: analytics?.configured_ppe_score_percent === null || analytics?.configured_ppe_score_percent === undefined
            ? "No scored people"
            : `${analytics.configured_ppe_score_percent}%`,
    };
    Object.entries(values).forEach(([id, value]) => {
        const element = document.getElementById(id);
        if (element) element.textContent = value === null || value === undefined ? "Unavailable" : String(value);
    });
    const resolutionContext = document.getElementById("homeResolutionContext");
    const resolutionProgress = document.getElementById("homeResolutionProgress");
    if (resolutionContext && resolutionProgress) {
        const resolved = Number(analytics?.resolved_violation_count || 0);
        const total = Number(analytics?.confirmed_violation_count || 0);
        const percentage = Number(analytics?.resolution_percentage || 0);
        resolutionContext.textContent = total
            ? `${percentage}% of ${total} confirmed violations`
            : "No confirmed violations yet";
        resolutionProgress.style.width = `${Math.max(0, Math.min(100, percentage))}%`;
        resolutionProgress.parentElement?.setAttribute("aria-valuenow", String(Math.max(0, Math.min(100, percentage))));
        resolutionProgress.parentElement?.setAttribute("aria-label", `${resolved} of ${total} violations resolved`);
    }
    const notice = document.getElementById("dashboardMetricsNotice");
    if (notice && analyticsResult.status === "rejected") {
        notice.hidden = false;
        notice.textContent = "Saved workplace metrics could not be loaded from the API.";
    } else if (notice) {
        notice.hidden = true;
    }
    if (analytics) renderDashboardCharts(analytics);
    else setDashboardChartFailure("Saved analysis charts could not be loaded. Check the API connection and refresh.");
}

const dashboardChartInstances = new Map();

function renderDashboardCharts(analytics) {
    const chartNotice = document.getElementById("dashboardChartNotice");
    const palette = ["#245ea8", "#087f8c", "#20856a", "#6d5bd0", "#37a0bc"];
    const categoryColors = { helmet: "#245ea8", vest: "#087f8c", gloves: "#20856a", boots: "#6d5bd0", goggles: "#37a0bc" };
    const colorForCategory = (label, index) => {
        const category = String(label || "").toLowerCase().replace(/^missing\s+/, "").replace(/^safety\s+/, "");
        return categoryColors[category] || palette[index % palette.length];
    };
    const chartSpecs = [
        {
            key: "Ppe",
            rows: analytics.ppe_class_distribution || [],
            type: "bar",
            color: (analytics.ppe_class_distribution || []).map((row, index) => colorForCategory(row.label, index)),
            label: "Detections",
            context: `${analytics.ppe_detection_count || 0} PPE detections across ${analytics.completed_analyses || 0} completed analyses`,
            empty: "No saved PPE detections yet.",
        },
        {
            key: "Violation",
            rows: analytics.violation_distribution || [],
            type: "bar",
            color: (analytics.violation_distribution || []).map((row, index) => colorForCategory(row.label, index)),
            label: "Confirmed violations",
            context: analytics.assessed_analyses_count > 0
        ? `${analytics.confirmed_violation_count || 0} unique confirmed records across ${analytics.assessed_analyses_count || 0} assessments`
                : "No saved safety assessments are available.",
            empty: analytics.assessed_analyses_count > 0
                ? "No confirmed PPE violations in saved assessments."
                : "No saved safety assessments are available.",
        },
        {
            key: "Outcome",
            rows: (analytics.assessment_outcome_distribution || []).map((row) => ({
                label: ({ confirmed_violation: "Confirmed Violation", no_violation: "No Violation", needs_review: "Needs Review" })[row.outcome] || row.outcome,
                count: row.count,
                outcome: row.outcome,
            })),
            type: "doughnut",
            color: ["#c74352", "#20856a", "#d28a18"],
            label: "Completed assessments",
            context: `${analytics.completed_analyses || 0} completed analyses · Needs Review is excluded from both final outcomes`,
            empty: "No completed assessment outcomes yet.",
        },
        {
            key: "History",
            rows: analytics.activity || [],
            type: "line",
            color: "#0f9d8a",
            label: "Completed analyses",
            context: `${analytics.completed_analyses || 0} completed analyses · dates shown where records exist`,
            empty: "No completed analyses recorded yet.",
        },
    ];

    chartSpecs.forEach((spec) => {
        const canvas = document.getElementById(`dashboard${spec.key}Chart`);
        const empty = document.getElementById(`dashboard${spec.key}Empty`);
        const context = document.getElementById(`dashboard${spec.key}Context`);
        if (!canvas || !empty || !context) return;
        dashboardChartInstances.get(spec.key)?.destroy();
        dashboardChartInstances.delete(spec.key);
        context.textContent = spec.context;
        const rows = spec.rows.filter((row) => Number(row.count) > 0);
        if (!rows.length) {
            canvas.hidden = true;
            empty.textContent = spec.empty;
            empty.hidden = false;
            return;
        }
        if (!window.Chart) {
            canvas.hidden = true;
            empty.textContent = "Charts are unavailable because the chart library could not load.";
            empty.hidden = false;
            if (chartNotice) {
                chartNotice.hidden = false;
                chartNotice.textContent = "Chart visuals could not load. Check the network connection to the chart library and refresh.";
            }
            return;
        }
        empty.hidden = true;
        canvas.hidden = false;
        const isLine = spec.type === "line";
        const isDonut = spec.type === "doughnut";
        const color = spec.key === "History" ? [spec.color] : spec.key === "Outcome"
            ? rows.map((row) => ({ "Confirmed Violation": "#c74352", "No Violation": "#20856a", "Needs Review": "#d28a18" })[row.label] || "#245ea8")
            : rows.map((row, index) => colorForCategory(row.label, index));
        const dataset = {
            label: spec.label,
            data: rows.map((row) => row.count),
            backgroundColor: isLine ? "rgba(31, 100, 163, 0.12)" : color.length > 1 ? color : color[0],
            borderColor: isLine ? "#1f64a3" : color.length > 1 ? "#ffffff" : color[0],
            borderWidth: color.length > 1 ? 1 : 2,
            borderRadius: isLine || isDonut ? 0 : 6,
            hoverBorderWidth: 2,
        };
        if (isLine) {
            dataset.fill = true;
            dataset.tension = 0.24;
            dataset.pointRadius = 4;
            dataset.pointHoverRadius = 6;
            dataset.pointBackgroundColor = "#0f9d8a";
            dataset.borderColor = "#0f9d8a";
            dataset.backgroundColor = "rgba(15, 157, 138, 0.14)";
        }
        dashboardChartInstances.set(spec.key, new Chart(canvas, {
            type: spec.type,
            data: { labels: rows.map((row) => row.label || row.date), datasets: [dataset] },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                onHover: (event, elements) => { if (event.native) event.native.target.style.cursor = ["Violation", "Outcome"].includes(spec.key) && elements.length ? "pointer" : "default"; },
                onClick: (_event, elements) => {
                    if (!elements.length) return;
                    const row = rows[elements[0].index];
                    if (spec.key === "Outcome" && row.outcome) {
                        window.location.href = `/reports.html?outcome=${encodeURIComponent(row.outcome)}`;
                    } else if (spec.key === "Violation") {
                        const category = String(row.label || "").toLowerCase().replace(/^missing\s+/, "");
                        if (["helmet", "vest", "gloves", "goggles", "boots"].includes(category)) {
                            window.location.href = `/reports.html?violations=true&violation_category=${encodeURIComponent(category)}`;
                        }
                    }
                },
                plugins: {
                    legend: { display: isDonut, position: "bottom" },
                    tooltip: { callbacks: { label: (item) => `${item.dataset.label}: ${item.parsed.y ?? item.parsed}` } },
                },
                scales: isDonut ? undefined : {
                    x: { ticks: { color: "#53657c", maxRotation: 0, autoSkip: true, font: { size: 12 } }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: "#53657c", precision: 0, font: { size: 12 } }, grid: { color: "rgba(101, 117, 139, 0.14)" } },
                },
            },
        }));
    });
    if (chartNotice && window.Chart) chartNotice.hidden = true;
}

function setDashboardChartFailure(message) {
    const notice = document.getElementById("dashboardChartNotice");
    if (notice) {
        notice.hidden = false;
        notice.textContent = message;
    }
    ["Ppe", "Violation", "History"].forEach((key) => {
        const canvas = document.getElementById(`dashboard${key}Chart`);
        const empty = document.getElementById(`dashboard${key}Empty`);
        const context = document.getElementById(`dashboard${key}Context`);
        if (canvas) canvas.hidden = true;
        if (empty) {
            empty.textContent = "Analysis data is unavailable.";
            empty.hidden = false;
        }
        if (context) context.textContent = "Could not load saved records.";
    });
}

function createActivityRow(record) {
    const row = document.createElement("tr");
    const file = makeElement("td", "file-cell", record.original_filename || "Uploaded media");
    const type = makeElement("td", "", record.media_type || "Unknown");
    const created = makeElement("td", "", formatDate(record.created_at));
    const status = makeElement("td");
    const statusTag = makeElement("span", `status-tag ${record.status}`, record.status);
    status.append(statusTag);
    const linkCell = makeElement("td");
    const link = makeElement("a", "text-link", "Workflow →");
    link.href = `/workflow?analysis_id=${encodeURIComponent(record.analysis_id)}`;
    linkCell.append(link);
    row.append(file, type, created, status, linkCell);
    return row;
}

function initUploadPage() {
    const form = document.getElementById("uploadForm");
    const dropzone = document.getElementById("dropzone");
    const fileInput = document.getElementById("fileInput");
    const chooseButton = document.getElementById("chooseButton");
    const analyzeButton = document.getElementById("analyzeButton");
    const uploadOnlyButton = document.getElementById("uploadOnlyButton");
    const clearButton = document.getElementById("clearButton");
    const uploadPrompt = document.getElementById("uploadPrompt");
    const fileInfo = document.getElementById("fileInfo");
    const fileName = document.getElementById("fileName");
    const fileSize = document.getElementById("fileSize");
    const readyStatus = document.getElementById("readyStatus");
    const imagePreview = document.getElementById("imagePreview");
    const videoPreview = document.getElementById("videoPreview");
    const progressWrap = document.getElementById("progressWrap");
    const progressLabel = document.getElementById("progressLabel");
    const message = document.getElementById("message");
    const resultPanel = document.getElementById("uploadResult");

    if (!form || !dropzone || !fileInput) return;

    function releasePreview() {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
    }

    function resetSelection() {
        selectedFile = null;
        fileInput.value = "";
        releasePreview();
        fileInfo.hidden = true;
        fileName.textContent = "";
        fileSize.textContent = "";
        uploadPrompt.hidden = false;
        readyStatus.hidden = true;
        imagePreview.hidden = true;
        imagePreview.removeAttribute("src");
        videoPreview.pause();
        videoPreview.hidden = true;
        videoPreview.removeAttribute("src");
        videoPreview.load();
        progressWrap.hidden = true;
        progressWrap.classList.remove("loading");
        progressLabel.textContent = "";
        analyzeButton.disabled = true;
        uploadOnlyButton.disabled = true;
        resultPanel.hidden = true;
        resultPanel.replaceChildren();
        setNotice(message, "");
    }

    function validateSelection(file) {
        const extension = file.name.split(".").pop().toLowerCase();
        const type = IMAGE_EXTENSIONS.has(extension) ? "image" : VIDEO_EXTENSIONS.has(extension) ? "video" : null;
        if (!type) return { error: "Unsupported file. Choose JPG, JPEG, PNG, WEBP, MP4, MOV, or AVI." };
        if (file.size === 0) return { error: "The selected file is empty." };
        if (file.size > MAX_FILE_SIZE) return { error: "File size exceeds the 50 MB limit." };
        return { type };
    }

    function selectFile(file) {
        if (!file || uploadInProgress) return;
        setNotice(message, "");
        resultPanel.hidden = true;
        resultPanel.replaceChildren();
        revokeDetachedMediaUrls();
        const validation = validateSelection(file);
        if (validation.error) {
            resetSelection();
            setNotice(message, validation.error, true);
            return;
        }

        releasePreview();
        selectedFile = file;
        previewUrl = URL.createObjectURL(file);
        uploadPrompt.hidden = true;
        fileInfo.hidden = false;
        fileName.textContent = file.name;
        fileSize.textContent = formatSize(file.size);
        readyStatus.hidden = false;
        analyzeButton.disabled = false;
        uploadOnlyButton.disabled = false;
        imagePreview.hidden = true;
        videoPreview.hidden = true;

        if (validation.type === "image") {
            imagePreview.src = previewUrl;
            imagePreview.hidden = false;
            imagePreview.onerror = () => setNotice(message, "The browser could not preview this image. Backend validation will still check its contents.", true);
        } else {
            videoPreview.src = previewUrl;
            videoPreview.hidden = false;
            videoPreview.onerror = () => setNotice(message, "This browser cannot preview the video codec. Backend validation will still check whether it can decode a frame.", true);
        }
    }

    async function uploadTo(endpoint) {
        if (!selectedFile || uploadInProgress) return;
        uploadInProgress = true;
        analyzeButton.disabled = true;
        uploadOnlyButton.disabled = true;
        chooseButton.disabled = true;
        clearButton.disabled = true;
        progressWrap.hidden = false;
        progressWrap.classList.add("loading");
        progressLabel.textContent = endpoint === "/api/analyze" ? "Validating media and checking PPE model..." : "Uploading and validating media...";
        setNotice(message, "");

        const formData = new FormData();
        formData.append("file", selectedFile);
        try {
            const data = await requestJson(endpoint, { method: "POST", body: formData, timeoutMs: 120000 });
            if (endpoint === "/api/analyze") notifyAnalyticsUpdated();
            if (endpoint === "/api/analyze" && data.status === "failed") {
                const workflowLink = makeElement("a", "text-link", "Open actual workflow status →");
                workflowLink.href = `/workflow?analysis_id=${encodeURIComponent(data.analysis_id)}`;
                resultPanel.hidden = false;
                resultPanel.replaceChildren(
                    makeElement("h2", "", "Analysis not completed"),
                    makeElement("p", "", `The file passed upload validation, but analysis did not complete. ${data.message}`),
                    workflowLink,
                    makeElement("p", "", `Analysis ID: ${data.analysis_id}`),
                );
                setNotice(message, data.message, true);
                return;
            }
            if (endpoint === "/api/analyze" && data.status === "completed") {
                const detections = Array.isArray(data.detections) ? data.detections : [];
                const workflowLink = makeElement("a", "text-link", "Open saved result →");
                workflowLink.href = `/workflow?analysis_id=${encodeURIComponent(data.analysis_id)}`;
                const summary = detections.length
                    ? `Real PPE inference returned ${detections.length} detection${detections.length === 1 ? "" : "s"}.`
                    : "Inference completed successfully and returned no configured PPE detections.";
                const detectionList = makeElement("ul", "detection-list");
                detections.forEach((detection) => {
                    const confidence = Number(detection.confidence);
                    const confidenceText = Number.isFinite(confidence)
                        ? `${(confidence * 100).toFixed(1)}% confidence`
                        : "confidence unavailable";
                    const boxText = Array.isArray(detection.bbox_xyxy)
                        ? ` · box ${detection.bbox_xyxy.map((value) => Math.round(value)).join(", ")}`
                        : "";
                    detectionList.append(makeElement(
                        "li",
                        "",
                        `${detection.class_name || "Unlabeled class"} · ${confidenceText}${boxText}`,
                    ));
                });
                let annotatedMedia = null;
                let downloadAnnotatedButton = null;
                if (data.annotated_url) {
                    const isVideo = data.media_type === "video";
                    annotatedMedia = makeElement(isVideo ? "video" : "img", "annotated-result-image");
                    if (isVideo) {
                        annotatedMedia.controls = true;
                        annotatedMedia.playsInline = true;
                    } else {
                        annotatedMedia.alt = "Image annotated with actual PPE model detections";
                    }
                    downloadAnnotatedButton = makeElement("button", "button button-muted", "Download annotated media");
                    downloadAnnotatedButton.type = "button";
                    downloadAnnotatedButton.disabled = true;
                }
                resultPanel.hidden = false;
                const resultContent = [
                    makeElement("h2", "", "PPE analysis completed"),
                    makeElement("p", "", summary),
                    detectionList,
                    makeElement("p", "", `Analysis ID: ${data.analysis_id}`),
                    workflowLink,
                ];
                if (annotatedMedia) resultContent.push(annotatedMedia, downloadAnnotatedButton);
                resultPanel.replaceChildren(...resultContent);
                revokeDetachedMediaUrls();
                if (annotatedMedia) {
                    const extension = data.media_type === "video" ? "mp4" : "jpg";
                    loadAuthenticatedMedia(annotatedMedia, data.annotated_url)
                        .then((objectUrl) => {
                            downloadAnnotatedButton.disabled = !objectUrl;
                            downloadAnnotatedButton.addEventListener("click", () => {
                                downloadAuthenticatedMedia(annotatedMedia, `annotated-${data.analysis_id}.${extension}`);
                            });
                        })
                        .catch((error) => setNotice(message, error.message, true));
                }
                setNotice(message, data.message || "PPE inference completed successfully.");
                return;
            }
            resultPanel.hidden = false;
            resultPanel.replaceChildren(
                makeElement("h2", "", "Upload validated"),
                makeElement("p", "", `${data.filename} was saved by the backend. No AI analysis was performed.`),
                makeElement("p", "", `${data.media_type} · ${formatSize(data.size_bytes)}`),
            );
            setNotice(message, data.message || "Media uploaded and validated. No AI analysis was performed.");
        } catch (error) {
            const analysisId = error.payload?.analysis_id;
            if (analysisId) {
                resultPanel.hidden = false;
                const workflowLink = makeElement("a", "text-link", "Open actual workflow status →");
                workflowLink.href = `/workflow?analysis_id=${encodeURIComponent(analysisId)}`;
                resultPanel.replaceChildren(
                    makeElement("h2", "", "Analysis not completed"),
                    makeElement("p", "", `The file passed upload validation, but analysis did not complete. ${error.message}`),
                    workflowLink,
                    makeElement("p", "", `Analysis ID: ${analysisId}`),
                );
            }
            setNotice(message, error.message, true);
        } finally {
            uploadInProgress = false;
            progressWrap.hidden = true;
            progressWrap.classList.remove("loading");
            analyzeButton.disabled = !selectedFile;
            uploadOnlyButton.disabled = !selectedFile;
            chooseButton.disabled = false;
            clearButton.disabled = false;
        }
    }

    chooseButton.addEventListener("click", () => {
        if (!uploadInProgress) fileInput.click();
    });
    fileInput.addEventListener("change", () => selectFile(fileInput.files[0]));
    analyzeButton.addEventListener("click", () => uploadTo("/api/analyze"));
    uploadOnlyButton.addEventListener("click", () => uploadTo("/api/upload"));
    clearButton.addEventListener("click", resetSelection);
    form.addEventListener("submit", (event) => event.preventDefault());

    dropzone.addEventListener("click", (event) => {
        if (event.target.closest("button, input, video") || uploadInProgress) return;
        fileInput.click();
    });
    dropzone.addEventListener("keydown", (event) => {
        if ((event.key === "Enter" || event.key === " ") && event.target === dropzone && !uploadInProgress) {
            event.preventDefault();
            fileInput.click();
        }
    });
    dropzone.addEventListener("dragover", (event) => {
        event.preventDefault();
        dropzone.classList.add("drag-over");
    });
    dropzone.addEventListener("dragleave", (event) => {
        event.preventDefault();
        dropzone.classList.remove("drag-over");
    });
    dropzone.addEventListener("drop", (event) => {
        event.preventDefault();
        dropzone.classList.remove("drag-over");
        selectFile(event.dataTransfer.files[0]);
    });
}

async function initWorkflowPage() {
    const analysisId = new URLSearchParams(window.location.search).get("analysis_id");
    const panel = document.getElementById("workflowDetail");
    if (!analysisId || !panel) return;

    try {
        const data = await requestJson(`/api/workflow/${encodeURIComponent(analysisId)}`);
        panel.hidden = false;
        const heading = makeElement("h2", "", `Analysis ${data.analysis_id} · ${data.status}`);
        const created = makeElement("p", "muted-copy", `Submitted ${formatDate(data.created_at)}`);
        const friendlyStepNames = {
            "Media upload": "Upload media",
            "File validation": "Validate media",
            "Media decoding": "Prepare media for review",
            "YOLOv8 PPE inference": "Identify people and available PPE",
            "Safety-rule evaluation": "Assess PPE exception indicators",
            "Persist analysis record": "Save analysis results",
        };
        const steps = document.createElement("ol");
        data.steps.forEach((step) => {
            const item = document.createElement("li");
            item.append(makeElement("span", "", friendlyStepNames[step.name] || "Analysis progress"), makeElement("span", `status-tag ${step.status}`, step.status));
            steps.append(item);
        });
        panel.replaceChildren(heading, created, steps);
        if (data.error) panel.append(makeElement("p", "notice error", data.error));
        if (data.safety_assessment_message) {
            panel.append(makeElement("p", "muted-copy", data.safety_assessment_message));
        }
    } catch (error) {
        panel.hidden = false;
        panel.replaceChildren(makeElement("p", "notice error", error.message));
    }
}

async function initResultsPage() {
    const tableBody = document.getElementById("resultsTable");
    const emptyState = document.getElementById("resultsEmpty");
    if (!tableBody || !emptyState) return;

    const statusFilter = document.getElementById("filterStatus");
    const mediaFilter = document.getElementById("filterMedia");
    const violationFilter = document.getElementById("filterViolations");
    const resolutionFilter = document.getElementById("filterResolutionStatus");
    const categoryFilter = document.getElementById("filterViolationCategory");
    const outcomeFilter = document.getElementById("filterOutcome");
    const fromFilter = document.getElementById("filterFrom");
    const toFilter = document.getElementById("filterTo");
    const refreshButton = document.getElementById("refreshResults");
    const previousPageButton = document.getElementById("resultsPrevious");
    const nextPageButton = document.getElementById("resultsNext");
    const pageStatus = document.getElementById("resultsPageStatus");
    const retryButton = document.getElementById("retryResults");
    const uploadLink = emptyState.querySelector('a[href="/upload"]');
    const pageSize = 100;
    let currentOffset = 0;
    let requestVersion = 0;
    const summaryReportButton = document.getElementById("downloadSummaryReport");
    summaryReportButton?.addEventListener("click", () => downloadWorkplaceSummaryPdf(summaryReportButton));
    const initialFilters = new URLSearchParams(window.location.search);
    const initialStatus = initialFilters.get("status");
    if (["completed", "failed", "processing", "pending", "queued"].includes(initialStatus) && statusFilter) statusFilter.value = initialStatus;
    const initialViolationFilter = initialFilters.get("violations");
    if (["true", "false"].includes(initialViolationFilter) && violationFilter) violationFilter.value = initialViolationFilter;
    const initialResolutionStatus = initialFilters.get("resolution_status");
    if (["pending", "reviewed", "resolved"].includes(initialResolutionStatus) && resolutionFilter) resolutionFilter.value = initialResolutionStatus;
    const initialViolationCategory = initialFilters.get("violation_category");
    if (["helmet", "vest", "gloves", "goggles", "boots"].includes(initialViolationCategory) && categoryFilter) categoryFilter.value = initialViolationCategory;
    const initialOutcome = initialFilters.get("outcome");
    if (["confirmed_violation", "no_violation", "needs_review"].includes(initialOutcome) && outcomeFilter) outcomeFilter.value = initialOutcome;

    async function load() {
        const activeRequest = ++requestVersion;
        const query = new URLSearchParams({ limit: String(pageSize), offset: String(currentOffset) });
        if (statusFilter.value) query.set("status", statusFilter.value);
        if (mediaFilter.value) query.set("media_type", mediaFilter.value);
        if (violationFilter.value) query.set("violations", violationFilter.value);
        if (resolutionFilter?.value) query.set("resolution_status", resolutionFilter.value);
        if (categoryFilter?.value) query.set("violation_category", categoryFilter.value);
        if (outcomeFilter?.value) query.set("outcome", outcomeFilter.value);
        if (fromFilter.value) query.set("date_from", fromFilter.value);
        if (toFilter.value) query.set("date_to", toFilter.value);
        if (pageStatus) pageStatus.textContent = "Loading saved analyses…";
        if (retryButton) {
            retryButton.hidden = true;
            retryButton.disabled = true;
        }
        emptyState.hidden = true;
        try {
            const { items, has_more: hasMore } = await requestJson(`/api/results?${query}`, { timeoutMs: 20000 });
            if (activeRequest !== requestVersion) return;
            const annotatedMedia = [];
            const originalMedia = [];
            const needsReviewSection = document.getElementById("needsReviewSection");
            const needsReviewRecords = items.filter((record) => record.status === "completed" && record.outcome === "needs_review");
            if (needsReviewSection) {
                needsReviewSection.hidden = !needsReviewRecords.length;
                const reviewList = document.createElement("div");
                reviewList.className = "needs-review-list";
                needsReviewRecords.forEach((record) => {
                    const card = makeElement("article", "needs-review-card");
                    const link = makeElement("a", "text-link", `${record.original_filename || "Saved analysis"} · ${formatDate(record.created_at)}`);
                    link.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
                    const preview = record.media_type === "video" ? makeElement("video", "needs-review-preview") : makeElement("img", "needs-review-preview");
                    if (record.media_type === "video") { preview.controls = true; preview.preload = "metadata"; preview.playsInline = true; }
                    else { preview.alt = `Original image for ${record.original_filename || "assessment needing review"}`; preview.loading = "lazy"; }
                    originalMedia.push({ element: preview, url: `/api/results/${encodeURIComponent(record.analysis_id)}/original`, downloadButton: null, filename: record.original_filename || "original-media" });
                    card.append(link, preview, makeElement("p", "muted-copy", reviewReason(record)));
                    if (record.can_review) {
                        const review = makeElement("button", "button button-primary button-small", "Review assessment");
                        review.type = "button";
                        review.addEventListener("click", () => openAssessmentReview(record));
                        card.append(review);
                    }
                    reviewList.append(card);
                });
                needsReviewSection.replaceChildren(
                    makeElement("p", "kicker", "SEPARATE REVIEW QUEUE"),
                    makeElement("h2", "", "Needs Review"),
                    makeElement("p", "", "These assessments are excluded from both final outcomes until an authorized reviewer records a decision."),
                    reviewList,
                );
            }
            tableBody.replaceChildren(...items.map((record) => {
                const row = document.createElement("tr");
                row.append(
                    makeElement("td", "file-cell", record.original_filename),
                    makeElement("td", "", record.media_type),
                    makeElement("td", "", formatDate(record.created_at)),
                    makeElement("td", "", ""),
                );
                const statusCell = row.lastElementChild;
                statusCell.append(makeElement("span", `status-tag ${record.status || ""}`, record.status || "Unknown"));
                const detectionCell = makeElement("td", "detection-output");
                const detections = Array.isArray(record.detections) ? record.detections : [];
                if (record.status !== "completed") {
                    detectionCell.textContent = "Inference did not complete";
                } else if (!detections.length) {
                    detectionCell.textContent = "No selected PPE classes detected";
                } else {
                    if (record.media_type === "video") {
                        // Compute per‑class detection counts
                        const classCounts = {};
                        detections.forEach(d => {
                            const cls = d.class_name || "unknown";
                            classCounts[cls] = (classCounts[cls] || 0) + 1;
                        });
                        const classSummary = Object.entries(classCounts)
                            .map(([cls, cnt]) => `${cls}: ${cnt}`)
                            .join(", ");
                        detectionCell.textContent = `Detections: ${detections.length}, ${classSummary}, Unique workers: unavailable`;
                    } else {
                        const detectionList = document.createElement("ul");
                        detections.forEach((detection) => {
                            const confidence = Number(detection.confidence);
                            const confidenceText = Number.isFinite(confidence)
                                ? `${(confidence * 100).toFixed(1)}%`
                                : "confidence unavailable";
                            const bounds = Array.isArray(detection.bbox_xyxy)
                                ? ` · box ${detection.bbox_xyxy.map((value) => Math.round(value)).join(", ")}`
                                : "";
                            detectionList.append(makeElement(
                                "li",
                                "",
                                `${detection.class_name || "Unlabeled class"} · ${confidenceText}${bounds}`,
                            ));
                        });
                        detectionCell.append(detectionList);
                    }
                }
                row.append(detectionCell);
                const outcomeCell = makeElement("td", "assessment-outcome-cell");
                const outcome = record.outcome || "needs_review";
                const outcomeLabels = { confirmed_violation: "Confirmed Violation", no_violation: "No Violation", needs_review: "Needs Review" };
                outcomeCell.append(makeElement("span", `assessment-outcome-tag outcome-${outcome}`, outcomeLabels[outcome] || "Needs Review"));
                row.append(outcomeCell);

                const violationCell = makeElement("td", "report-violations-cell");
                const violationDetails = Array.isArray(record.safety_assessment?.violation_details)
                    ? record.safety_assessment.violation_details
                    : [];
                const visibleViolationDetails = violationDetails.filter((violation) => {
                    const statusMatches = !resolutionFilter?.value || (violation.resolution_status || "pending") === resolutionFilter.value;
                    const categoryMatches = !categoryFilter?.value || String(violation.item || "").toLowerCase() === categoryFilter.value;
                    return statusMatches && categoryMatches;
                });
                const uniqueViolations = new Map();
                visibleViolationDetails.forEach((violation) => {
                    const key = violation.violation_id || `${violation.person_id || "person"}:${String(violation.item || "").toLowerCase()}`;
                    if (!uniqueViolations.has(key)) uniqueViolations.set(key, violation);
                });
                if (!uniqueViolations.size) {
                    if (record.status !== "completed" || !record.safety_assessment) {
                        violationCell.textContent = "Assessment unavailable";
                    } else if (record.outcome === "no_violation") {
                        violationCell.append(makeElement("strong", "assessment-compliant", "SAFE · No Violation"));
                        violationCell.append(makeElement("p", "muted-copy", "All configured PPE items were positively verified for every assessed person."));
                    } else if (record.outcome === "needs_review") {
                        violationCell.append(makeElement("strong", "assessment-review-needed", "Needs Review"));
                        violationCell.append(makeElement("p", "muted-copy", reviewReason(record)));
                        if (record.can_review) {
                            const reviewButton = makeElement("button", "button button-muted button-small", "Review");
                            reviewButton.type = "button";
                            reviewButton.addEventListener("click", () => openAssessmentReview(record));
                            violationCell.append(reviewButton);
                        }
                    } else {
                        violationCell.append(makeElement("strong", "assessment-violation", "Confirmed Violation"));
                        violationCell.append(makeElement("p", "muted-copy", "Saved violation details are unavailable; open the analysis record."));
                    }
                } else {
                    uniqueViolations.forEach((violation) => {
                        const summary = makeElement("div", "report-violation-summary");
                        const categoryLabel = {
                            helmet: "Helmet", vest: "Vest", gloves: "Gloves", goggles: "Goggles", boots: "Boots",
                        }[String(violation.item || "").toLowerCase()] || "PPE";
                        summary.append(
                            makeElement("span", "", `${violation.person_id || "Person"} · Missing ${categoryLabel}`),
                            makeElement("span", `resolution-badge resolution-${violation.resolution_status || "pending"}`, violation.resolution_status === "resolved" ? "Resolved" : (violation.resolution_status === "reviewed" ? "In Review" : "Pending")),
                        );
                        violationCell.append(summary);
                    });
                    const manageLink = makeElement("a", "text-link", "Manage violations");
                    manageLink.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
                    violationCell.append(manageLink);
                }
                row.append(violationCell);

                const originalCell = makeElement("td", "annotated-cell original-media-cell");
                const originalUrl = `/api/results/${encodeURIComponent(record.analysis_id)}/original`;
                const originalElement = record.media_type === "video" ? makeElement("video", "annotated-thumb") : makeElement("img", "annotated-thumb");
                if (record.media_type === "video") { originalElement.controls = true; originalElement.preload = "metadata"; originalElement.playsInline = true; }
                else { originalElement.alt = `Original media for ${record.original_filename}`; originalElement.loading = "lazy"; }
                originalCell.append(originalElement);
                const originalDownload = makeElement("button", "button button-muted button-small", "Download original");
                originalDownload.type = "button"; originalDownload.disabled = true;
                originalCell.append(originalDownload);
                originalMedia.push({ element: originalElement, url: originalUrl, downloadButton: originalDownload, filename: record.original_filename || "original-media" });
                row.append(originalCell);

                const annotatedCell = makeElement("td", "annotated-cell");
                if (record.annotated_filename) {
                    const mediaUrl = `/api/results/${encodeURIComponent(record.analysis_id)}/annotated`;
                    const downloadButton = makeElement("button", "button button-muted button-small", "Download");
                    downloadButton.type = "button";
                    downloadButton.disabled = true;
                    if (record.media_type === "video") {
                        const videoElm = makeElement("video", "annotated-thumb");
                        videoElm.controls = true;
                        videoElm.preload = "metadata";
                        videoElm.playsInline = true;
                        videoElm.autoplay = false;
                        videoElm.muted = false;
                        videoElm.style.maxWidth = "300px";
                        annotatedCell.append(videoElm, downloadButton);
                        annotatedMedia.push({ element: videoElm, url: mediaUrl, downloadButton, filename: record.annotated_filename });
                    } else {
                        const annotatedLink = makeElement("a", "text-link", "Open annotated media");
                        annotatedLink.href = "#";
                        annotatedLink.setAttribute("aria-disabled", "true");
                        annotatedLink.target = "_blank";
                        annotatedLink.rel = "noopener";
                        const annotatedImage = makeElement("img", "annotated-thumb");
                        annotatedImage.alt = `PPE detections annotated for ${record.original_filename}`;
                        annotatedImage.loading = "lazy";
                        annotatedLink.appendChild(annotatedImage);
                        annotatedCell.append(annotatedLink, downloadButton);
                        annotatedMedia.push({ element: annotatedImage, url: mediaUrl, link: annotatedLink, downloadButton, filename: record.annotated_filename });
                    }
                } else {
                    annotatedCell.textContent = "Not generated";
                }
                row.append(annotatedCell);
                const reportCell = makeElement("td", "report-cell");
                const reportBtn = makeElement("button", "button button-muted button-small", "PDF Report");
                reportBtn.type = "button";
                reportBtn.title = `Download PDF Report for ${record.original_filename}`;
                reportBtn.addEventListener("click", () => {
                    downloadPdfReport(record.analysis_id, reportBtn, "resultsNotice");
                });
                reportCell.append(reportBtn);
                row.append(reportCell);

                const linkCell = makeElement("td");
                const viewLink = makeElement("a", "text-link", "View →");
                viewLink.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
                const originalButton = makeElement("button", "button button-muted button-small", "Download original");
                originalButton.type = "button";
                originalButton.addEventListener("click", () => downloadOriginalAnalysisMedia(
                    record.analysis_id,
                    record.original_filename,
                    originalButton,
                ));
                linkCell.append(viewLink, originalButton);
                row.append(linkCell);
                return row;
            }));
            revokeDetachedMediaUrls();
            originalMedia.forEach(({ element, url, downloadButton, filename }) => {
                loadAuthenticatedMedia(element, url).then(() => {
                    if (!downloadButton) return;
                    downloadButton.disabled = false;
                    downloadButton.addEventListener("click", () => downloadAuthenticatedMedia(element, filename));
                }).catch(() => element.replaceWith(makeElement("span", "muted-copy", "Original media unavailable")));
            });
            annotatedMedia.forEach(({ element, url, link, downloadButton, filename }) => {
                loadAuthenticatedMedia(element, url)
                    .then((objectUrl) => {
                        if (!objectUrl) return;
                        if (link) {
                            link.href = objectUrl;
                            link.removeAttribute("aria-disabled");
                        }
                        downloadButton.disabled = false;
                        downloadButton.addEventListener("click", () => {
                            downloadAuthenticatedMedia(element, filename);
                        });
                    })
                    .catch(() => {
                        const unavailable = makeElement("span", "muted-copy", "Annotated media unavailable");
                        element.parentElement?.replaceChildren(unavailable);
                        revokeDetachedMediaUrls();
                    });
            });
            emptyState.hidden = items.length > 0;
            emptyState.removeAttribute("role");
            emptyState.querySelector("h2").textContent = "No report records";
            emptyState.querySelector("p").textContent = "No saved analyses match these filters. Upload media to create a reportable record.";
            if (retryButton) retryButton.hidden = true;
            if (uploadLink) uploadLink.hidden = false;
            previousPageButton.disabled = currentOffset === 0;
            nextPageButton.disabled = !hasMore;
            pageStatus.textContent = items.length
                ? `Showing records ${currentOffset + 1}–${currentOffset + items.length}${hasMore ? " · more available" : " · end of records"}`
                : "No records on this page";
        } catch (error) {
            if (activeRequest !== requestVersion) return;
            tableBody.replaceChildren();
            revokeDetachedMediaUrls();
            emptyState.hidden = false;
            emptyState.setAttribute("role", "alert");
            emptyState.querySelector("h2").textContent = "Reports could not be loaded";
            emptyState.querySelector("p").textContent = error.message || "The saved analysis records could not be retrieved.";
            if (retryButton) retryButton.hidden = false;
            if (uploadLink) uploadLink.hidden = true;
            previousPageButton.disabled = currentOffset === 0;
            nextPageButton.disabled = true;
            pageStatus.textContent = "Saved records are unavailable";
        } finally {
            if (activeRequest === requestVersion && retryButton) retryButton.disabled = false;
        }
    }

    const filters = [statusFilter, mediaFilter, violationFilter, resolutionFilter, categoryFilter, outcomeFilter, fromFilter, toFilter];
    filters.forEach((filter) => filter?.addEventListener("change", () => {
        currentOffset = 0;
        load();
    }));
    previousPageButton.addEventListener("click", () => {
        currentOffset = Math.max(0, currentOffset - pageSize);
        load();
    });
    nextPageButton.addEventListener("click", () => {
        currentOffset += pageSize;
        load();
    });
    refreshButton.addEventListener("click", load);
    retryButton?.addEventListener("click", load);
    document.querySelectorAll("[data-report-outcome]").forEach((card) => card.addEventListener("click", () => {
        if (outcomeFilter) outcomeFilter.value = card.dataset.reportOutcome || "";
        currentOffset = 0;
        outcomeFilter?.scrollIntoView({ behavior: "smooth", block: "center" });
        load();
    }));
    const summaryCountTargets = {
        confirmed_violation: "reportConfirmedCount", no_violation: "reportCompliantCount", needs_review: "reportReviewCount",
    };
    async function loadOutcomeCounts() {
        try {
            const data = await requestJson("/api/analytics");
            const counts = data.assessment_outcome_distribution || [];
            Object.entries(summaryCountTargets).forEach(([outcome, id]) => {
                const row = counts.find((item) => item.outcome === outcome);
                const target = document.getElementById(id);
                if (target) target.textContent = Number(row?.count || 0).toLocaleString();
            });
        } catch {
            Object.values(summaryCountTargets).forEach((id) => { const node = document.getElementById(id); if (node) node.textContent = "Unavailable"; });
        }
    }
    function reviewReason(record) {
        const assessment = record.safety_assessment || {};
        const people = Array.isArray(assessment.person_assessments) ? assessment.person_assessments : [];
        if (!people.length) return assessment.message || "No person-level assessment evidence was available.";
        return people.map((person) => {
            const items = person.all_supported_items || person.assessed_items || [];
            const summary = items.map((item) => `${item.item}: ${item.status || "unknown"}${item.reason ? ` (${item.reason})` : ""}`).join(", ");
            return `${person.person_id || "Person"}: ${summary || person.reason || "incomplete PPE evidence"}`;
        }).join(" · ");
    }
    let activeReviewRecord = null;
    const reviewDialog = document.getElementById("assessmentReviewModal");
    const reviewForm = document.getElementById("assessmentReviewForm");
    function setReviewFields() {
        const confirming = document.getElementById("assessmentReviewDecision").value === "confirmed_violation";
        document.getElementById("assessmentReviewViolationFields").hidden = !confirming;
        document.getElementById("assessmentReviewPerson").required = confirming;
        document.getElementById("assessmentReviewItem").required = confirming;
    }
    async function openAssessmentReview(record) {
        activeReviewRecord = record;
        const notice = document.getElementById("assessmentReviewNotice");
        notice.hidden = true;
        document.getElementById("assessmentReviewMediaName").textContent = `${record.original_filename || "Saved analysis"} · ${formatDate(record.created_at)}`;
        const evidence = document.getElementById("assessmentReviewEvidence");
        evidence.replaceChildren(makeElement("p", "", reviewReason(record)));
        const people = record.safety_assessment?.person_assessments || [];
        const personSelect = document.getElementById("assessmentReviewPerson");
        personSelect.replaceChildren(...people.map((person) => new Option(person.person_id || "Person", person.person_id || "")));
        const itemSelect = document.getElementById("assessmentReviewItem");
        const itemLabels = { helmet: "Helmet", vest: "Safety Vest", gloves: "Gloves", boots: "Boots", goggles: "Goggles" };
        const updateReviewItems = () => {
            const person = people.find((entry) => String(entry.person_id) === personSelect.value);
            const required = person?.configured_items || record.safety_assessment?.configured_required_items || record.safety_assessment?.required_items || Object.keys(itemLabels);
            itemSelect.replaceChildren(...required.filter((item) => itemLabels[item]).map((item) => new Option(itemLabels[item], item)));
        };
        personSelect.onchange = updateReviewItems;
        updateReviewItems();
        const historyTarget = document.getElementById("assessmentReviewHistory");
        historyTarget.replaceChildren(makeElement("p", "muted-copy", "Loading review history…"));
        reviewDialog.showModal();
        try {
            const { reviews = [] } = await requestJson(`/api/results/${encodeURIComponent(record.analysis_id)}/review-history`);
            historyTarget.replaceChildren(makeElement("h3", "", "Review history"), ...(reviews.length ? reviews.map((entry) => makeElement("p", "", `${entry.decision} · ${formatDate(entry.changed_at)} · ${entry.changed_by}${entry.person_id ? ` · ${entry.person_id} / ${entry.item || ""}` : ""} · ${entry.notes}`)) : [makeElement("p", "muted-copy", "No review decisions recorded yet.")]));
        } catch (error) { historyTarget.replaceChildren(makeElement("p", "notice error", error.message)); }
    }
    document.getElementById("assessmentReviewDecision")?.addEventListener("change", setReviewFields);
    ["closeAssessmentReview", "cancelAssessmentReview"].forEach((id) => document.getElementById(id)?.addEventListener("click", () => reviewDialog?.close()));
    reviewForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!activeReviewRecord) return;
        const submit = document.getElementById("saveAssessmentReview");
        const decision = document.getElementById("assessmentReviewDecision").value;
        submit.disabled = true;
        try {
            await requestJson(`/api/results/${encodeURIComponent(activeReviewRecord.analysis_id)}/review`, {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ decision, notes: document.getElementById("assessmentReviewNotes").value.trim(), person_id: decision === "confirmed_violation" ? document.getElementById("assessmentReviewPerson").value : null, item: decision === "confirmed_violation" ? document.getElementById("assessmentReviewItem").value : null }),
            });
            reviewDialog.close();
            broadcastViolationResolutionChanged();
            await Promise.all([load(), loadOutcomeCounts()]);
        } catch (error) {
            const notice = document.getElementById("assessmentReviewNotice"); notice.textContent = error.message; notice.hidden = false;
        } finally { submit.disabled = false; }
    });
    loadOutcomeCounts();
    window.addEventListener("vigilantai-violation-resolution-updated", load);
    if ("BroadcastChannel" in window) {
        const resolutionChannel = new BroadcastChannel("vigilantai-analytics");
        resolutionChannel.addEventListener("message", (event) => {
            if (["violation-resolution-updated", "analysis-saved"].includes(event.data?.type)) {
                load();
                loadOutcomeCounts();
            }
        });
    }
    window.addEventListener("storage", (event) => {
        if (["vigilantai-violation-resolution-updated", "vigilantai-analysis-updated"].includes(event.key)) {
            load();
            loadOutcomeCounts();
        }
    });
    await load();
}

function broadcastViolationResolutionChanged() {
    try {
        if ("BroadcastChannel" in window) {
            const channel = new BroadcastChannel("vigilantai-analytics");
            channel.postMessage({ type: "violation-resolution-updated" });
            channel.close();
        }
        localStorage.setItem("vigilantai-violation-resolution-updated", String(Date.now()));
        window.dispatchEvent(new CustomEvent("vigilantai-violation-resolution-updated"));
    } catch {
        // The current view is already updated; browser storage can be unavailable.
    }
}

async function initRowReportsPage() {
    const list = document.getElementById("resultsList");
    if (!list) return;
    const filters = {
        status: document.getElementById("filterStatus"), outcome: document.getElementById("filterOutcome"),
        media: document.getElementById("filterMedia"), resolution: document.getElementById("filterResolutionStatus"),
        category: document.getElementById("filterViolationCategory"), violations: document.getElementById("filterViolations"),
        from: document.getElementById("filterFrom"), to: document.getElementById("filterTo"),
    };
    const pageSize = 40;
    const outcomeNames = { needs_review: "Needs Review", confirmed_violation: "Confirmed Violation", no_violation: "No Violation" };
    const itemNames = { helmet: "Helmet", vest: "Safety Vest", gloves: "Gloves", boots: "Boots", goggles: "Goggles" };
    const sections = {
        needs_review: { body: document.getElementById("needsReviewRows"), section: document.getElementById("needsReviewSection"), count: document.getElementById("needsReviewCount") },
        confirmed_violation: { body: document.getElementById("confirmedReportsRows"), section: document.getElementById("confirmedReportsSection"), count: document.getElementById("confirmedReportsCount") },
        no_violation: { body: document.getElementById("noViolationRows"), section: document.getElementById("noViolationSection"), count: document.getElementById("noViolationCount") },
    };
    const previousButton = document.getElementById("resultsPrevious");
    const nextButton = document.getElementById("resultsNext");
    const pageStatus = document.getElementById("resultsPageStatus");
    const summaryButton = document.getElementById("downloadSummaryReport");
    const emptyState = document.getElementById("resultsEmpty");
    const dialog = document.getElementById("assessmentReviewModal");
    const notice = document.getElementById("assessmentReviewNotice");
    let offset = 0;
    let activeRecord = null;
    let pendingDecision = null;
    let reviewFindings = [];
    let verifiedPresence = [];
    const objectUrls = new Set();
    summaryButton?.addEventListener("click", () => downloadWorkplaceSummaryPdf(summaryButton));

    const initial = new URLSearchParams(window.location.search);
    for (const [key, element] of Object.entries(filters)) {
        const queryKey = ({ media: "media_type", resolution: "resolution_status", category: "violation_category", from: "date_from", to: "date_to" })[key] || key;
        const value = initial.get(queryKey);
        if (value && [...element.options].some((option) => option.value === value)) element.value = value;
    }
    const revokeMediaUrls = () => { objectUrls.forEach((url) => URL.revokeObjectURL(url)); objectUrls.clear(); };
    const addMediaPreview = async (record, cell) => {
        const filename = record.annotated_filename;
        if (!filename) { cell.append(makeElement("span", "muted-copy", "Unavailable")); return; }
        const video = record.media_type === "video";
        const media = makeElement(video ? "video" : "img", "report-table-preview");
        if (video) { media.controls = true; media.preload = "metadata"; media.playsInline = true; }
        else { media.alt = `Annotated preview for ${record.original_filename || "saved report"}`; media.loading = "lazy"; }
        cell.append(media);
        const url = `/api/results/${encodeURIComponent(record.analysis_id)}/annotated`;
        try {
            const blob = await fetchAuthenticatedBlob(url);
            const objectUrl = URL.createObjectURL(blob);
            objectUrls.add(objectUrl);
            media.src = objectUrl;
            if (video) media.load();
        } catch { media.remove(); cell.append(makeElement("span", "muted-copy", "Unavailable")); }
    };
    const makeAction = (label, handler, className = "button button-muted button-small") => {
        const button = makeElement("button", className, label);
        button.type = "button";
        button.addEventListener("click", handler);
        return button;
    };
    const downloadMedia = async (record, kind, button) => {
        const url = `/api/results/${encodeURIComponent(record.analysis_id)}/${kind}`;
        const storedName = kind === "annotated" ? record.annotated_filename : record.original_filename;
        if (kind === "annotated" && !record.annotated_filename) return;
        button.disabled = true;
        try {
            const blob = await fetchAuthenticatedBlob(url);
            const objectUrl = URL.createObjectURL(blob);
            objectUrls.add(objectUrl);
            const anchor = document.createElement("a");
            anchor.href = objectUrl;
            anchor.download = storedName || `vigilantai-${kind}`;
            anchor.hidden = true;
            document.body.append(anchor);
            anchor.click();
            anchor.remove();
        } catch (error) {
            const resultNotice = document.getElementById("resultsNotice");
            if (resultNotice) { resultNotice.textContent = error.message || `Could not download ${kind} media.`; resultNotice.hidden = false; }
        } finally { button.disabled = false; }
    };
    const missingSummary = (record, outcome) => {
        if (outcome === "no_violation") return makeElement("span", "report-none-found", "None");
        const violations = record.safety_assessment?.violation_details || [];
        if (outcome === "confirmed_violation") {
            const categories = [...new Set(violations.map((entry) => String(entry.item || "").toLowerCase()).filter((item) => itemNames[item]))];
            if (!categories.length) return makeElement("span", "muted-copy", "Confirmed violation recorded");
            const wrap = makeElement("div", "report-category-chips");
            const confirmed = violations.filter((entry) => itemNames[String(entry.item || "").toLowerCase()]);
            confirmed.forEach((entry) => {
                const item = String(entry.item).toLowerCase();
                const person = entry.person_id ? ` · ${entry.person_id}` : "";
                wrap.append(makeElement("span", "report-category-chip", `Missing ${itemNames[item]}${person}`));
            });
            return wrap;
        }
        const people = record.safety_assessment?.person_assessments || [];
        if (!people.length) return makeElement("span", "muted-copy", "Evidence needs inspection");
        const unknownByPerson = people.map((person) => {
            const items = person.all_supported_items || person.assessed_items || [];
            const uncertain = items.filter((entry) => entry.status !== "present" && entry.status !== "missing");
            const shortItems = uncertain.map((entry) => itemNames[entry.item] || entry.item).filter(Boolean);
            return shortItems.length ? `${person.person_id || "Person"}: ${shortItems.join(", ")}` : null;
        }).filter(Boolean);
        return makeElement("span", "muted-copy", unknownByPerson.join(" · ") || "Evidence needs inspection");
    };
    const openReview = async (record) => {
        activeRecord = record;
        pendingDecision = null;
        document.getElementById("assessmentReviewMediaName").textContent = `${record.original_filename || "Saved analysis"} · ${formatDate(record.created_at)}`;
        document.getElementById("assessmentReviewEvidence").replaceChildren(makeElement("p", "review-person-summary", record.safety_assessment?.person_assessments?.map((person) => {
            const states = (person.all_supported_items || person.assessed_items || []).map((entry) => `${itemNames[entry.item] || entry.item}: ${entry.status === "present" ? "Present" : "Needs review"}`);
            return `${person.person_id || "Person"} · ${states.join(" · ")}`;
        }).join(" | ") || "Review the saved media and available PPE evidence."));
        const people = record.safety_assessment?.person_assessments || [];
        const requiredItems = record.safety_assessment?.configured_required_items || record.safety_assessment?.required_items || Object.keys(itemNames);
        const findingsHost = document.getElementById("assessmentReviewFindings");
        reviewFindings = people.length ? [{ person_id: people[0].person_id, item: (people[0].configured_items || requiredItems).find((item) => itemNames[item]) || "helmet" }] : [];
        const renderFindingRows = () => {
            findingsHost.replaceChildren(...reviewFindings.map((finding, index) => {
                const row = makeElement("div", "assessment-review-finding-row");
                const personSelect = makeElement("select");
                personSelect.setAttribute("aria-label", `Person for finding ${index + 1}`);
                personSelect.replaceChildren(...people.map((person) => new Option(person.person_id || "Person", person.person_id || "")));
                personSelect.value = finding.person_id;
                personSelect.addEventListener("change", () => { finding.person_id = personSelect.value; renderFindingRows(); });
                const person = people.find((entry) => String(entry.person_id) === finding.person_id);
                const allowed = (person?.configured_items || requiredItems).filter((item) => itemNames[item]);
                const itemSelect = makeElement("select");
                itemSelect.setAttribute("aria-label", `Missing PPE for finding ${index + 1}`);
                itemSelect.replaceChildren(...allowed.map((item) => new Option(itemNames[item], item)));
                itemSelect.value = allowed.includes(finding.item) ? finding.item : (allowed[0] || "");
                itemSelect.addEventListener("change", () => { finding.item = itemSelect.value; });
                row.append(personSelect, itemSelect);
                if (reviewFindings.length > 1) row.append(makeAction("Remove", () => { reviewFindings.splice(index, 1); renderFindingRows(); }));
                return row;
            }));
        };
        renderFindingRows();
        document.getElementById("addAssessmentReviewFinding").onclick = () => {
            if (!people.length) return;
            const person = people[0];
            const allowed = (person.configured_items || requiredItems).filter((item) => itemNames[item]);
            reviewFindings.push({ person_id: person.person_id, item: allowed[0] || "helmet" });
            renderFindingRows();
        };
        document.getElementById("assessmentReviewViolationFields").hidden = true;
        document.getElementById("assessmentReviewNotesLabel").hidden = true;
        document.getElementById("assessmentReviewNotes").value = "";
        document.getElementById("confirmViolationReview").hidden = false;
        verifiedPresence = [];
        document.getElementById("markNoViolationReview").hidden = false;
        document.getElementById("markNoViolationReview").disabled = !people.length;
        document.getElementById("markNoViolationReview").title = "Verify every required PPE item for each person before saving No Violation.";
        document.getElementById("assessmentReviewPresenceFields").hidden = true;
        document.getElementById("assessmentReviewPresenceFields").replaceChildren();
        document.getElementById("saveAssessmentReview").hidden = true;
        notice.hidden = true;
        dialog.showModal();
        const history = document.getElementById("assessmentReviewHistory");
        try {
            const { reviews = [] } = await requestJson(`/api/results/${encodeURIComponent(record.analysis_id)}/review-history`);
            history.replaceChildren(makeElement("h3", "", "Review history"), ...(reviews.length ? reviews.map((entry) => makeElement("p", "", `${outcomeNames[entry.decision] || "Review"} · ${formatDate(entry.changed_at)} · ${entry.notes}`)) : [makeElement("p", "muted-copy", "No review decisions yet.")]));
        } catch (error) { history.replaceChildren(makeElement("p", "notice error", error.message)); }
    };
    const saveReview = async (decision) => {
        const notes = document.getElementById("assessmentReviewNotes").value.trim();
        if (!notes) { notice.textContent = "Add a short review note before saving."; notice.hidden = false; return; }
        const saveButton = document.getElementById("saveAssessmentReview");
        saveButton.disabled = true;
        try {
            const presenceChecklist = document.getElementById("assessmentReviewPresenceFields");
            const checkedPresence = [...presenceChecklist.querySelectorAll("input[type=checkbox]:checked")].map((input) => ({ person_id: input.dataset.person, item: input.dataset.item }));
            await requestJson(`/api/results/${encodeURIComponent(activeRecord.analysis_id)}/review`, {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ decision, notes, findings: decision === "confirmed_violation" ? reviewFindings : undefined, verified_present: decision === "no_violation" ? checkedPresence : undefined }),
            });
            dialog.close();
            broadcastViolationResolutionChanged();
            await loadReports();
        } catch (error) { notice.textContent = error.message || "Could not save review decision."; notice.hidden = false; }
        finally { saveButton.disabled = false; }
    };
    document.getElementById("confirmViolationReview").addEventListener("click", () => {
        pendingDecision = "confirmed_violation";
        document.getElementById("assessmentReviewViolationFields").hidden = false;
        document.getElementById("assessmentReviewNotesLabel").hidden = false;
        document.getElementById("confirmViolationReview").hidden = true;
        document.getElementById("markNoViolationReview").hidden = true;
        const save = document.getElementById("saveAssessmentReview"); save.hidden = false; save.textContent = "Save confirmed violation";
    });
    document.getElementById("markNoViolationReview").addEventListener("click", () => {
        pendingDecision = "no_violation";
        const people = activeRecord?.safety_assessment?.person_assessments || [];
        const required = activeRecord?.safety_assessment?.configured_required_items || activeRecord?.safety_assessment?.required_items || Object.keys(itemNames);
        const presenceHost = document.getElementById("assessmentReviewPresenceFields");
        const checkboxes = [];
        for (const person of people) {
            const results = person.all_supported_items || person.assessed_items || [];
            const byItem = new Map(results.map((entry) => [entry.item, entry]));
            const fieldset = document.createElement("fieldset");
            fieldset.append(makeElement("legend", "", person.person_id || "Person"));
            for (const item of required) {
                if (!itemNames[item]) continue;
                const label = makeElement("label", "assessment-review-presence-item");
                const checkbox = document.createElement("input");
                checkbox.type = "checkbox";
                checkbox.dataset.person = person.person_id;
                checkbox.dataset.item = item;
                const result = byItem.get(item);
                checkbox.checked = result?.status === "present" && (result?.positive_evidence || []).length > 0;
                checkbox.addEventListener("change", updatePresenceSaveState);
                label.append(checkbox, document.createTextNode(`${itemNames[item]} verified present`));
                fieldset.append(label);
                checkboxes.push(checkbox);
            }
            presenceHost.append(fieldset);
        }
        presenceHost.hidden = false;
        document.getElementById("assessmentReviewNotesLabel").hidden = false;
        document.getElementById("confirmViolationReview").hidden = true;
        document.getElementById("markNoViolationReview").hidden = true;
        const save = document.getElementById("saveAssessmentReview"); save.hidden = false; save.textContent = "Save No Violation";
        updatePresenceSaveState();
    });
    function updatePresenceSaveState() {
        const checkboxes = [...document.querySelectorAll("#assessmentReviewPresenceFields input[type=checkbox]")];
        const save = document.getElementById("saveAssessmentReview");
        save.disabled = !checkboxes.length || checkboxes.some((checkbox) => !checkbox.checked);
    }
    document.getElementById("saveAssessmentReview").addEventListener("click", () => { if (pendingDecision) saveReview(pendingDecision); });
    ["closeAssessmentReview", "cancelAssessmentReview"].forEach((id) => document.getElementById(id)?.addEventListener("click", () => dialog.close()));

    const loadReports = async () => {
        revokeMediaUrls();
        for (const section of Object.values(sections)) section.body.replaceChildren(makeElement("tr", "", ""));
        pageStatus.textContent = "Loading reports…";
        const query = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
        if (filters.status.value) query.set("status", filters.status.value);
        if (filters.outcome.value) query.set("outcome", filters.outcome.value);
        if (filters.media.value) query.set("media_type", filters.media.value);
        if (filters.resolution.value) query.set("resolution_status", filters.resolution.value);
        if (filters.category.value) query.set("violation_category", filters.category.value);
        if (filters.violations.value) query.set("violations", filters.violations.value);
        if (filters.from.value) query.set("date_from", filters.from.value);
        if (filters.to.value) query.set("date_to", filters.to.value);
        try {
            const result = await requestJson(`/api/results?${query}`);
            const pageCounts = { needs_review: 0, confirmed_violation: 0, no_violation: 0 };
            for (const [outcome, section] of Object.entries(sections)) {
                section.section.hidden = Boolean(filters.outcome.value && filters.outcome.value !== outcome);
                section.body.replaceChildren();
            }
            for (const record of (result.items || [])) {
                const outcome = record.status === "completed" ? (record.outcome || "needs_review") : "needs_review";
                const section = sections[outcome] || sections.needs_review;
                pageCounts[outcome] = (pageCounts[outcome] || 0) + 1;
                const row = document.createElement("tr");
                const mediaCell = makeElement("td", "report-filename-cell");
                mediaCell.append(makeElement("strong", "", record.original_filename || "Saved analysis"));
                if (record.status !== "completed") mediaCell.append(makeElement("small", "muted-copy", `Analysis ${record.status || "pending"}`));
                const typeCell = makeElement("td", "report-nowrap", record.media_type === "video" ? "Video" : "Image");
                const dateCell = makeElement("td", "report-nowrap", formatDate(record.created_at));
                const finalStatus = record.status !== "completed" ? "Needs Review" : (outcomeNames[outcome] || "Needs Review");
                const statusCell = makeElement("td", "report-nowrap");
                statusCell.append(makeElement("span", `assessment-outcome-tag outcome-${outcome}`, finalStatus));
                const missingCell = makeElement("td", "report-missing-cell");
                missingCell.append(missingSummary(record, outcome));
                const previewCell = makeElement("td", "report-preview-cell");
                const actionsCell = makeElement("td", "report-actions-cell");
                if (outcome === "needs_review" && record.status === "completed" && record.can_review) {
                    actionsCell.append(makeAction("Inspect Evidence", () => openReview(record), "button button-primary button-small"));
                } else {
                    const inspect = makeElement("a", "button button-muted button-small", "Inspect Evidence");
                    inspect.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
                    actionsCell.append(inspect);
                }
                actionsCell.append(makeAction("Download Original", (event) => downloadMedia(record, "original", event.currentTarget)));
                if (record.annotated_filename) actionsCell.append(makeAction("Download Annotated Media", (event) => downloadMedia(record, "annotated", event.currentTarget)));
                if (record.status === "completed") actionsCell.append(makeAction("Download PDF", (event) => downloadPdfReport(record.analysis_id, event.currentTarget, "resultsNotice"), "button button-muted button-small"));
                row.append(mediaCell, typeCell, dateCell, statusCell, missingCell, previewCell, actionsCell);
                section.body.append(row);
                addMediaPreview(record, previewCell);
            }
            for (const section of Object.values(sections)) {
                const outcome = Object.entries(sections).find(([, value]) => value === section)?.[0];
                const currentPageCount = pageCounts[outcome] || 0;
                section.count.textContent = `${currentPageCount} on this page`;
                if (!section.body.children.length) {
                    const row = makeElement("tr", "report-empty-row");
                    const cell = makeElement("td", "", "No reports in this section.");
                    cell.colSpan = 7;
                    row.append(cell);
                    section.body.replaceChildren(row);
                }
            }
            emptyState.hidden = Number(result.total_count || 0) !== 0;
            pageStatus.textContent = `Showing ${result.items?.length || 0} of ${(result.total_count || 0).toLocaleString()} matching reports`;
            previousButton.disabled = offset === 0;
            nextButton.disabled = !result.has_more;
        } catch (error) {
            for (const section of Object.values(sections)) section.body.replaceChildren();
            list.prepend(makeElement("p", "notice error", error.message || "Reports could not be loaded."));
            pageStatus.textContent = "Reports unavailable";
            previousButton.disabled = true; nextButton.disabled = true;
        }
    };
    document.getElementById("refreshResults")?.addEventListener("click", () => { offset = 0; loadReports(); });
    Object.values(filters).forEach((element) => element?.addEventListener("change", () => { offset = 0; loadReports(); }));
    previousButton.addEventListener("click", () => { offset = Math.max(0, offset - pageSize); loadReports(); });
    nextButton.addEventListener("click", () => { offset += pageSize; loadReports(); });
    window.addEventListener("vigilantai-violation-resolution-updated", loadReports);
    if ("BroadcastChannel" in window) {
        const channel = new BroadcastChannel("vigilantai-analytics");
        channel.addEventListener("message", (event) => { if (["violation-resolution-updated", "analysis-saved"].includes(event.data?.type)) loadReports(); });
    }
    window.addEventListener("storage", (event) => { if (["vigilantai-violation-resolution-updated", "vigilantai-analysis-updated"].includes(event.key)) loadReports(); });
    window.addEventListener("pagehide", revokeMediaUrls, { once: true });
    await loadReports();
}

async function initCompactReportsPage() {
    const list = document.getElementById("resultsList");
    const queue = document.getElementById("needsReviewList");
    if (!list || !queue) return;
    const outcomeFilter = document.getElementById("filterOutcome");
    const mediaFilter = document.getElementById("filterMedia");
    const statusFilter = document.getElementById("filterStatus");
    const resolutionFilter = document.getElementById("filterResolutionStatus");
    const categoryFilter = document.getElementById("filterViolationCategory");
    const violationFilter = document.getElementById("filterViolations");
    const fromFilter = document.getElementById("filterFrom");
    const toFilter = document.getElementById("filterTo");
    const pageStatus = document.getElementById("resultsPageStatus");
    const previousButton = document.getElementById("resultsPrevious");
    const nextButton = document.getElementById("resultsNext");
    const emptyState = document.getElementById("resultsEmpty");
    const summaryButton = document.getElementById("downloadSummaryReport");
    const pageSize = 40;
    let offset = 0;
    let hasMore = false;
    let activeRecord = null;
    let pendingDecision = null;
    const activeObjectUrls = [];
    const dialog = document.getElementById("assessmentReviewModal");
    const reviewNotice = document.getElementById("assessmentReviewNotice");
    const itemNames = { helmet: "Helmet", vest: "Safety Vest", gloves: "Gloves", boots: "Boots", goggles: "Goggles" };

    summaryButton?.addEventListener("click", () => downloadWorkplaceSummaryPdf(summaryButton));
    const initial = new URLSearchParams(window.location.search);
    if (["confirmed_violation", "no_violation"].includes(initial.get("outcome"))) outcomeFilter.value = initial.get("outcome");
    if (["image", "video"].includes(initial.get("media_type"))) mediaFilter.value = initial.get("media_type");
    if (["completed", "failed", "processing", "pending", "queued"].includes(initial.get("status"))) statusFilter.value = initial.get("status");
    if (["pending", "reviewed", "resolved"].includes(initial.get("resolution_status"))) resolutionFilter.value = initial.get("resolution_status");
    if (["helmet", "vest", "gloves", "goggles", "boots"].includes(initial.get("violation_category"))) categoryFilter.value = initial.get("violation_category");
    if (["true", "false"].includes(initial.get("violations"))) violationFilter.value = initial.get("violations");
    if (initial.get("date_from")) fromFilter.value = initial.get("date_from");
    if (initial.get("date_to")) toFilter.value = initial.get("date_to");

    const friendlyAssessment = (record) => {
        const people = record.safety_assessment?.person_assessments || [];
        if (!people.length) return "Review the saved image and available person detections.";
        return people.map((person) => {
            const items = person.all_supported_items || person.assessed_items || [];
            const states = items.map((entry) => `${itemNames[entry.item] || entry.item}: ${entry.status === "present" ? "Present" : "Needs review"}`);
            return `${person.person_id || "Person"} · ${states.join(" · ") || "PPE needs review"}`;
        }).join(" | ");
    };
    const mediaPreview = async (record, kind, host) => {
        const name = kind === "annotated" ? record.annotated_filename : record.original_filename;
        const path = kind === "annotated" ? `/api/results/${encodeURIComponent(record.analysis_id)}/annotated` : `/api/results/${encodeURIComponent(record.analysis_id)}/original`;
        if (!name) { host.append(makeElement("span", "muted-copy", "Annotated image unavailable")); return; }
        const isVideo = record.media_type === "video";
        const image = makeElement(isVideo ? "video" : "img", "report-card-preview");
        if (isVideo) { image.controls = true; image.preload = "metadata"; image.playsInline = true; }
        else { image.alt = `${kind === "annotated" ? "Annotated" : "Original"} media for ${record.original_filename || "saved analysis"}`; image.loading = "lazy"; }
        host.append(image);
        try {
            const blob = await fetchAuthenticatedBlob(path);
            const objectUrl = URL.createObjectURL(blob);
            activeObjectUrls.push(objectUrl);
            image.src = objectUrl;
            if (isVideo) image.load();
            const download = makeElement("a", "button button-muted button-small", kind === "annotated" ? "Download image" : "Download original");
            download.href = objectUrl;
            download.download = name || "report-image";
            host.append(download);
        } catch {
            image.remove();
            host.append(makeElement("span", "muted-copy", kind === "annotated" ? "Annotated image unavailable" : "Original image unavailable"));
        }
    };
    const violationCategories = (record) => {
        const details = record.safety_assessment?.violation_details || [];
        const unique = [...new Set(details.map((v) => String(v.item || "").toLowerCase()).filter((item) => itemNames[item]))];
        return unique.map((item) => itemNames[item]);
    };
    const buildReportCard = async (record) => {
        const card = makeElement("article", "previous-report-card");
        const head = makeElement("div", "previous-report-head");
        const info = makeElement("div", "");
        info.append(makeElement("h3", "", record.original_filename || "Saved analysis"), makeElement("p", "muted-copy", formatDate(record.created_at)));
        const statusText = record.status !== "completed" ? (record.status === "failed" ? "Analysis failed" : `Analysis ${record.status || "pending"}`) : (record.outcome === "no_violation" ? "No Violation" : "Confirmed Violation");
        const statusClass = record.status !== "completed" ? "report-outcome-muted" : (record.outcome === "no_violation" ? "outcome-no_violation" : "outcome-confirmed_violation");
        head.append(info, makeElement("span", `assessment-outcome-tag ${statusClass}`, statusText));
        card.append(head);
        const content = makeElement("div", "previous-report-content");
        const categories = violationCategories(record);
        const details = makeElement("div", "previous-report-details");
        if (record.status === "completed" && record.outcome === "no_violation") {
            details.append(makeElement("p", "report-status-copy", "All required PPE verified present."));
        } else if (record.status === "completed") {
            details.append(makeElement("p", "report-status-copy", "Confirmed missing PPE"));
            if (categories.length) {
                const chips = makeElement("div", "report-category-chips");
                categories.forEach((category) => chips.append(makeElement("span", "report-category-chip", `Missing ${category}`)));
                details.append(chips);
            } else details.append(makeElement("span", "muted-copy", "Confirmed violation record"));
            const persons = [...new Set((record.safety_assessment?.violation_details || []).map((v) => v.person_id).filter(Boolean))];
            if (persons.length) details.append(makeElement("p", "muted-copy", persons.join(", ")));
        } else details.append(makeElement("p", "report-status-copy", `Analysis status: ${record.status || "pending"}.`));
        const previewHost = makeElement("div", "report-preview-actions");
        content.append(details, previewHost);
        card.append(content);
        const actions = makeElement("div", "previous-report-actions");
        if (record.status === "completed") {
            const pdf = makeElement("button", "button button-primary button-small", "Download PDF");
            pdf.type = "button";
            pdf.addEventListener("click", () => downloadPdfReport(record.analysis_id, pdf, "resultsNotice"));
            actions.append(pdf);
        }
        const view = makeElement("a", "button button-muted button-small", "Open report");
        view.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
        actions.append(view);
        if (record.outcome === "confirmed_violation") {
            const manage = makeElement("a", "text-link", "Manage violations");
            manage.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
            actions.append(manage);
        }
        card.append(actions);
        await mediaPreview(record, "annotated", previewHost);
        return card;
    };
    const loadNeedsReview = async () => {
        const section = document.getElementById("needsReviewSection");
        const count = document.getElementById("needsReviewCount");
        try {
            const { items = [] } = await requestJson("/api/results?status=completed&outcome=needs_review&limit=200&offset=0");
            section.hidden = items.length === 0;
            count.textContent = items.length ? `${items.length} awaiting review` : "";
            const cards = await Promise.all(items.map(async (record) => {
                const card = makeElement("article", "needs-review-card");
                const text = makeElement("div", "needs-review-copy");
                text.append(makeElement("h3", "", record.original_filename || "Saved analysis"), makeElement("p", "muted-copy", formatDate(record.created_at)), makeElement("p", "review-person-summary", friendlyAssessment(record)));
                const imageHost = makeElement("div", "report-preview-actions");
                const actions = makeElement("div", "needs-review-actions");
                if (record.can_review) {
                    const inspect = makeElement("button", "button button-muted button-small", "Inspect evidence");
                    inspect.type = "button";
                    inspect.addEventListener("click", () => openReview(record));
                    actions.append(inspect);
                }
                card.append(text, imageHost, actions);
                await mediaPreview(record, "original", imageHost);
                return card;
            }));
            queue.replaceChildren(...cards);
        } catch (error) {
            section.hidden = false;
            queue.replaceChildren(makeElement("p", "notice error", error.message || "Needs Review queue could not be loaded."));
        }
    };
    const loadReports = async () => {
        list.replaceChildren(makeElement("p", "muted-copy", "Loading saved reports…"));
        try {
            const query = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
            if (statusFilter.value) query.set("status", statusFilter.value);
            if (outcomeFilter.value) query.set("outcome", outcomeFilter.value);
            if (mediaFilter.value) query.set("media_type", mediaFilter.value);
            if (resolutionFilter.value) query.set("resolution_status", resolutionFilter.value);
            if (categoryFilter.value) query.set("violation_category", categoryFilter.value);
            if (violationFilter.value) query.set("violations", violationFilter.value);
            if (fromFilter.value) query.set("date_from", fromFilter.value);
            if (toFilter.value) query.set("date_to", toFilter.value);
            const { items = [], has_more: more = false } = await requestJson(`/api/results?${query}`);
            hasMore = more;
            const finalReports = items.filter((record) => record.outcome !== "needs_review");
            const cards = await Promise.all(finalReports.map(buildReportCard));
            list.replaceChildren(...(cards.length ? cards : [makeElement("p", "muted-copy", "No previous reports match these filters.")]));
            emptyState.hidden = true;
            pageStatus.textContent = `${finalReports.length} report${finalReports.length === 1 ? "" : "s"} on this page`;
            previousButton.disabled = offset === 0;
            nextButton.disabled = !hasMore;
        } catch (error) {
            list.replaceChildren(makeElement("p", "notice error", error.message || "Previous reports could not be loaded."));
        }
    };
    const openReview = async (record) => {
        activeRecord = record;
        pendingDecision = null;
        document.getElementById("assessmentReviewMediaName").textContent = `${record.original_filename || "Saved analysis"} · ${formatDate(record.created_at)}`;
        document.getElementById("assessmentReviewEvidence").replaceChildren(makeElement("p", "review-person-summary", friendlyAssessment(record)));
        const people = record.safety_assessment?.person_assessments || [];
        const personSelect = document.getElementById("assessmentReviewPerson");
        personSelect.replaceChildren(...people.map((person) => new Option(person.person_id || "Person", person.person_id || "")));
        const itemSelect = document.getElementById("assessmentReviewItem");
        const updateItems = () => {
            const person = people.find((candidate) => String(candidate.person_id) === personSelect.value);
            const required = person?.configured_items || record.safety_assessment?.configured_required_items || record.safety_assessment?.required_items || Object.keys(itemNames);
            itemSelect.replaceChildren(...required.filter((item) => itemNames[item]).map((item) => new Option(itemNames[item], item)));
        };
        personSelect.onchange = updateItems;
        updateItems();
        document.getElementById("assessmentReviewViolationFields").hidden = true;
        document.getElementById("assessmentReviewNotesLabel").hidden = true;
        document.getElementById("assessmentReviewNotes").value = "";
        document.getElementById("confirmViolationReview").hidden = false;
        document.getElementById("markNoViolationReview").hidden = false;
        document.getElementById("saveAssessmentReview").hidden = true;
        reviewNotice.hidden = true;
        const history = document.getElementById("assessmentReviewHistory");
        history.replaceChildren(makeElement("p", "muted-copy", "Loading review history…"));
        dialog.showModal();
        try {
            const { reviews = [] } = await requestJson(`/api/results/${encodeURIComponent(record.analysis_id)}/review-history`);
            history.replaceChildren(makeElement("h3", "", "Review history"), ...(reviews.length ? reviews.map((entry) => makeElement("p", "", `${entry.decision === "confirmed_violation" ? "Confirmed Violation" : entry.decision === "no_violation" ? "No Violation" : "Review"} · ${formatDate(entry.changed_at)}${entry.person_id ? ` · ${entry.person_id} / ${itemNames[entry.item] || entry.item || ""}` : ""} · ${entry.notes}`)) : [makeElement("p", "muted-copy", "No review decisions yet.")]));
        } catch (error) { history.replaceChildren(makeElement("p", "notice error", error.message)); }
    };
    const submitDecision = async (decision) => {
        if (!activeRecord) return;
        const notesLabel = document.getElementById("assessmentReviewNotesLabel");
        const notes = document.getElementById("assessmentReviewNotes").value.trim();
        if (!notes) { reviewNotice.textContent = "Add a short review note before saving."; reviewNotice.hidden = false; notesLabel.hidden = false; return; }
        const save = document.getElementById("saveAssessmentReview");
        save.disabled = true;
        try {
            await requestJson(`/api/results/${encodeURIComponent(activeRecord.analysis_id)}/review`, {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ decision, notes, person_id: decision === "confirmed_violation" ? document.getElementById("assessmentReviewPerson").value : null, item: decision === "confirmed_violation" ? document.getElementById("assessmentReviewItem").value : null }),
            });
            dialog.close();
            broadcastViolationResolutionChanged();
            await Promise.all([loadReports(), loadNeedsReview()]);
        } catch (error) { reviewNotice.textContent = error.message || "Could not save review decision."; reviewNotice.hidden = false; }
        finally { save.disabled = false; }
    };
    document.getElementById("confirmViolationReview").addEventListener("click", () => {
        pendingDecision = "confirmed_violation";
        document.getElementById("assessmentReviewViolationFields").hidden = false;
        document.getElementById("assessmentReviewNotesLabel").hidden = false;
        document.getElementById("confirmViolationReview").hidden = true;
        document.getElementById("markNoViolationReview").hidden = true;
        document.getElementById("saveAssessmentReview").hidden = false;
        document.getElementById("saveAssessmentReview").textContent = "Save confirmed violation";
    });
    document.getElementById("markNoViolationReview").addEventListener("click", () => {
        pendingDecision = "no_violation";
        document.getElementById("assessmentReviewNotesLabel").hidden = false;
        document.getElementById("confirmViolationReview").hidden = true;
        document.getElementById("markNoViolationReview").hidden = true;
        document.getElementById("saveAssessmentReview").hidden = false;
        document.getElementById("saveAssessmentReview").textContent = "Save No Violation";
    });
    document.getElementById("saveAssessmentReview").addEventListener("click", () => pendingDecision && submitDecision(pendingDecision));
    ["closeAssessmentReview", "cancelAssessmentReview"].forEach((id) => document.getElementById(id)?.addEventListener("click", () => dialog.close()));
    document.getElementById("refreshResults")?.addEventListener("click", () => { offset = 0; loadReports(); loadNeedsReview(); });
    [statusFilter, outcomeFilter, mediaFilter, resolutionFilter, categoryFilter, violationFilter, fromFilter, toFilter].forEach((filter) => filter?.addEventListener("change", () => { offset = 0; loadReports(); }));
    document.getElementById("resultsPrevious")?.addEventListener("click", () => { offset = Math.max(0, offset - pageSize); loadReports(); });
    document.getElementById("resultsNext")?.addEventListener("click", () => { offset += pageSize; loadReports(); });
    window.addEventListener("vigilantai-violation-resolution-updated", () => { loadReports(); loadNeedsReview(); });
    if ("BroadcastChannel" in window) {
        const channel = new BroadcastChannel("vigilantai-analytics");
        channel.addEventListener("message", (event) => { if (["violation-resolution-updated", "analysis-saved"].includes(event.data?.type)) { loadReports(); loadNeedsReview(); } });
    }
    window.addEventListener("storage", (event) => { if (["vigilantai-violation-resolution-updated", "vigilantai-analysis-updated"].includes(event.key)) { loadReports(); loadNeedsReview(); } });
    window.addEventListener("pagehide", () => activeObjectUrls.forEach((url) => URL.revokeObjectURL(url)), { once: true });
    await Promise.all([loadReports(), loadNeedsReview()]);
}

function renderViolationResolutionDetails(panel, violations, analysisId) {
    panel.replaceChildren(makeElement("h3", "", `Confirmed PPE Violations (${violations.length})`));
    const seen = new Set();
    const uniqueViolations = violations.filter((violation) => {
        const key = violation.violation_id || `${violation.person_id || "person"}:${String(violation.item || "").toLowerCase()}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
    uniqueViolations.forEach((violation) => {
        const card = makeElement("article", "violation-resolution-card");
        const header = makeElement("div", "violation-resolution-header");
        header.append(
            makeElement("strong", "", `${violation.person_id || "Person"} · Missing ${violation.item || "PPE"}`),
            makeElement("span", `resolution-badge resolution-${violation.resolution_status || "pending"}`, violation.resolution_status === "resolved" ? "Resolved" : (violation.resolution_status === "reviewed" ? "In Review" : "Pending")),
        );
        card.append(header, makeElement("p", "muted-copy", `${violation.class_name || "Explicit missing-PPE signal"} · ${Number.isFinite(Number(violation.confidence)) ? `${(Number(violation.confidence) * 100).toFixed(1)}% confidence` : "confidence unavailable"}`));
        if (violation.resolved_at) card.append(makeElement("p", "violation-resolution-meta", `Resolved ${formatDate(violation.resolved_at)}${violation.resolved_by ? ` · by ${violation.resolved_by}` : ""}`));
        if (violation.resolution_remarks) card.append(makeElement("p", "violation-resolution-remarks", violation.resolution_remarks));

        const actions = makeElement("div", "violation-resolution-actions");
        const action = makeElement("button", violation.resolution_status === "resolved" ? "button button-muted button-small" : "button button-primary button-small", violation.resolution_status === "resolved" ? "Reopen violation" : "Mark as resolved");
        action.type = "button";
        action.disabled = !violation.violation_id;
        action.title = violation.violation_id ? "Update this saved violation's resolution status" : "Resolution tracking is unavailable for this legacy entry";
        action.addEventListener("click", async () => {
            const nextStatus = violation.resolution_status === "resolved" ? "pending" : "resolved";
            const verb = nextStatus === "resolved" ? "mark this PPE violation as resolved" : "reopen this PPE violation";
            if (!window.confirm(`Are you sure you want to ${verb}?`)) return;
            const remarks = window.prompt("Optional resolution remarks:", "");
            if (remarks === null) return;
            action.disabled = true;
            const originalText = action.textContent;
            action.textContent = nextStatus === "resolved" ? "Resolving…" : "Reopening…";
            try {
                const updated = await requestJson(`/api/violations/${encodeURIComponent(violation.violation_id)}/status`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ status: nextStatus, remarks: remarks.trim() || null }),
                });
                Object.assign(violation, {
                    resolution_status: updated.status,
                    resolved_at: updated.resolved_at,
                    resolved_by: updated.resolved_by,
                    resolution_remarks: updated.remarks,
                });
                broadcastViolationResolutionChanged();
                renderViolationResolutionDetails(panel, violations, analysisId);
            } catch (error) {
                action.disabled = false;
                action.textContent = originalText;
                setNotice(document.getElementById("detailError"), error.message, true);
            }
        });
        actions.append(action);

        const history = document.createElement("details");
        history.className = "violation-history-details";
        const historySummary = document.createElement("summary");
        historySummary.textContent = "Resolution history";
        const historyList = document.createElement("ul");
        history.append(historySummary, historyList);
        history.addEventListener("toggle", async () => {
            if (!history.open || history.dataset.loaded) return;
            history.dataset.loaded = "true";
            try {
                const { items = [] } = await requestJson(`/api/violations/${encodeURIComponent(violation.violation_id)}/history`);
                historyList.replaceChildren(...items.map((entry) => makeElement(
                    "li",
                    "",
                    `${entry.previous_status ? `${entry.previous_status} → ` : ""}${entry.new_status} · ${formatDate(entry.changed_at)} · ${entry.changed_by}${entry.remarks ? ` · ${entry.remarks}` : ""}`,
                )));
                if (!items.length) historyList.append(makeElement("li", "", "No status changes recorded."));
            } catch (error) {
                history.dataset.loaded = "";
                historyList.replaceChildren(makeElement("li", "", error.message));
            }
        });
        card.append(actions, history);
        panel.append(card);
    });
}

async function initAnalysisDetailPage() {
    const analysisId = new URLSearchParams(window.location.search).get("id") ||
        decodeURIComponent(window.location.pathname.split("/").filter(Boolean).pop() || "");
    const detailContent = document.getElementById("detailContent");
    const detailError = document.getElementById("detailError");
    if (!analysisId) {
        setNotice(detailError, "Analysis ID is missing.", true);
        return;
    }

    try {
        const record = await requestJson(`/api/results/${encodeURIComponent(analysisId)}`);
        detailContent.hidden = false;
        document.getElementById("detailTitle").textContent = record.original_filename || "Analysis detail";
        document.getElementById("detailFilename").textContent = record.original_filename || "Saved analysis";
        const status = document.getElementById("detailStatus");
        status.textContent = record.status;
        status.dataset.state = record.status === "completed" ? "available" : "unavailable";
        document.getElementById("detailOriginalName").textContent = record.original_filename || "Unknown";
        document.getElementById("detailMediaType").textContent = record.media_type || "Unknown";
        document.getElementById("detailSubmitted").textContent = formatDate(record.created_at);
        document.getElementById("detailId").textContent = record.analysis_id;

        const workflowLink = document.getElementById("detailWorkflow");
        workflowLink.href = `/workflow?analysis_id=${encodeURIComponent(record.analysis_id)}`;

        const downloadReportBtn = document.getElementById("downloadReportBtn");
        if (downloadReportBtn) {
            downloadReportBtn.hidden = false;
            downloadReportBtn.addEventListener("click", () => {
                downloadPdfReport(record.analysis_id, downloadReportBtn, "detailError");
            });
        }

        const detections = Array.isArray(record.detections) ? record.detections : [];
        const detectionCounts = {};
        detections.forEach((item) => {
            const label = String(item.class_name || "unknown");
            detectionCounts[label] = (detectionCounts[label] || 0) + 1;
        });
        const ppeSummary = Object.entries(detectionCounts)
            .filter(([label]) => !["person", "none"].includes(label.toLowerCase()))
            .map(([label, count]) => `${label}: ${count}`)
            .join(", ") || "No PPE classes detected";
        document.getElementById("detailDetectionSummary").textContent =
            `${detections.length} total object detections · PPE: ${ppeSummary}`;
        const detectionList = document.getElementById("detailDetections");
        const detectionEmpty = document.getElementById("detailDetectionEmpty");
        const failure = document.getElementById("detailFailure");
        if (record.status === "failed") {
            setNotice(failure, record.error || "Inference did not complete.", true);
            detectionEmpty.textContent = "No detections were saved because inference did not complete.";
            detectionEmpty.hidden = false;
        } else if (!detections.length) {
            detectionEmpty.textContent = "Inference completed, but no configured classes were detected.";
            detectionEmpty.hidden = false;
        } else {
            if (record.media_type === "video") {
                // Summarize video detections: total count and unique people
                const totalDet = detections.length;
                const uniquePeople = new Set(
                    detections
                        .filter(d => String(d.class_name || "").toLowerCase() === "person")
                        .map(d => (d.bbox_xyxy || []).join(","))
                ).size;
                detectionList.replaceChildren(
                    makeElement("li", "", `Detections: ${totalDet}, Unique people: ${uniquePeople}`)
                );
            } else {
                detectionList.replaceChildren(...detections.map((detection) => {
                    const item = makeElement("li", "detail-detection");
                    const confidence = Number(detection.confidence);
                    const confidenceText = Number.isFinite(confidence)
                        ? `${(confidence * 100).toFixed(1)}%`
                        : "Unavailable";
                    const coordinates = Array.isArray(detection.bbox_xyxy)
                        ? detection.bbox_xyxy.map((value) => Number(value).toFixed(2)).join(", ")
                        : "Unavailable";
                    item.append(
                        makeElement("strong", "", detection.class_name || "Unlabeled class"),
                        makeElement("span", "", `Confidence ${confidenceText}`),
                        makeElement("span", "", `Bounding box [x1, y1, x2, y2]: ${coordinates}`),
                    );
                    if (detection.frame_index !== undefined) {
                        item.append(makeElement("span", "", `Video frame ${detection.frame_index}`));
                    }
                    return item;
                }));
            }
            detectionList.hidden = false;
        }

        const figure = document.getElementById("detailAnnotationFigure");
        const annotationEmpty = document.getElementById("detailAnnotationEmpty");
        const download = document.getElementById("downloadAnnotated");
        if (record.annotated_filename && record.status === "completed") {
            const annotationUrl = `/api/results/${encodeURIComponent(record.analysis_id)}/annotated`;
            const annotatedImage = document.getElementById("detailAnnotatedImage");
            const annotatedVideo = document.getElementById("detailAnnotatedVideo");
            const isVideo = record.media_type === "video";
            const annotatedElement = isVideo ? annotatedVideo : annotatedImage;
            annotatedImage.hidden = isVideo;
            annotatedVideo.hidden = !isVideo;
            figure.hidden = false;
            download.hidden = false;
            download.disabled = true;
            loadAuthenticatedMedia(annotatedElement, annotationUrl)
                .then((objectUrl) => {
                    if (!objectUrl) return;
                    download.disabled = false;
                    download.addEventListener("click", () => {
                        downloadAuthenticatedMedia(annotatedElement, record.annotated_filename);
                    });
                })
                .catch(() => {
                    figure.hidden = true;
                    download.hidden = true;
                    annotationEmpty.textContent = "The saved annotation is no longer available.";
                    annotationEmpty.hidden = false;
                });
        } else {
            annotationEmpty.textContent = "No annotated image was generated for this analysis.";
            annotationEmpty.hidden = false;
        }

        const assessment = record.safety_assessment;
        const videoSummary = assessment?.video_summary;
        const videoSummaryPanel = document.getElementById("detailVideoSummary");
        if (record.media_type === "video" && videoSummary && videoSummaryPanel) {
            videoSummaryPanel.hidden = false;
            document.getElementById("detailVideoMetrics").textContent = [
                `${videoSummary.frames_processed ?? "Unavailable"} sampled frames processed of ${videoSummary.total_frames ?? "unavailable"} total frames`,
                `${videoSummary.total_object_detections ?? record.detections?.length ?? 0} object detections`,
                `${videoSummary.person_detections ?? "Unavailable"} person detections`,
                `${videoSummary.ppe_detections ?? "Unavailable"} PPE detections`,
                `${videoSummary.explicit_missing_ppe_detections ?? "Unavailable"} explicit model-indicated exceptions`,
            ].join(" · ");
            document.getElementById("detailVideoTracking").textContent =
                `Unique tracked workers: ${videoSummary.unique_worker_count ?? "unavailable"}. ${videoSummary.unique_worker_count_status || "Cross-frame tracking is not configured."}`;
        }
        const assessmentStatus = document.getElementById("safetyAssessmentStatus");
        const assessmentSummary = document.getElementById("safetyAssessmentSummary");
        const scoringFormula = document.getElementById("safetyScoringFormula");
        const personList = document.getElementById("personSafetyAssessments");
        const assessmentEmpty = document.getElementById("safetyAssessmentEmpty");
        const violationPanel = document.getElementById("safetyViolationDetails");

        if (!assessment) {
            assessmentStatus.textContent = "Not assessed";
            assessmentStatus.className = "status-tag";
            assessmentSummary.textContent = "No person-level assessment was saved for this analysis. Existing records are not retroactively scored.";
            assessmentEmpty.textContent = "No saved scores or PPE rule evaluations are available for this record.";
            assessmentEmpty.hidden = false;
        } else {
            assessmentStatus.textContent = assessment.status || "unknown";
            assessmentStatus.className = `status-tag ${assessment.status === "completed" ? "completed" : "failed"}`;
            assessmentSummary.textContent = assessment.message || "Saved assessment result.";
            const requiredItems = Array.isArray(assessment.required_items)
                ? assessment.required_items.join(", ")
                : "not configured";
            const weights = assessment.weights && typeof assessment.weights === "object"
                ? Object.entries(assessment.weights).map(([item, weight]) => `${item} ${weight}`).join(", ")
                : "unavailable";
            scoringFormula.textContent = assessment.score_formula
                ? `${assessment.score_formula} Required: ${requiredItems}. Weights: ${weights}. PPE confidence threshold: ${assessment.ppe_confidence_threshold ?? "unavailable"}; person threshold: ${assessment.person_confidence_threshold ?? "unavailable"}.`
                : "No score formula was saved for this analysis.";

            const people = Array.isArray(assessment.person_assessments)
                ? assessment.person_assessments
                : [];
            if (people.length) {
                personList.replaceChildren(...people.map((person) => {
                    const article = makeElement("article", "person-safety-card");
                    const scoreText = Number.isFinite(person.safety_score)
                        ? `${Number(person.safety_score).toFixed(1)} / 100`
                        : "Not scored";
                    article.append(
                        makeElement("h3", "", `${person.person_id || "Person"} · ${scoreText}`),
                        makeElement("p", "muted-copy", `Risk: ${person.risk_level === "insufficient_data" ? "INCONCLUSIVE" : (person.risk_level || "INCONCLUSIVE")} · Detection confidence: ${person.person_confidence ?? "unavailable"}`),
                        makeElement("p", "muted-copy", `Person box [x1, y1, x2, y2]: ${Array.isArray(person.person_bbox_xyxy) ? person.person_bbox_xyxy.join(", ") : "unavailable"}`),
                    );
                    if (person.score_basis) article.append(makeElement("p", "muted-copy", person.score_basis));

                    const itemList = document.createElement("ul");
                    (person.all_supported_items || person.assessed_items || []).forEach((item) => {
                        const itemRow = document.createElement("li");
                        const itemStatus = item.status === "present" ? "SAFE – PPE detected"
                            : ["missing", "explicitly_missing"].includes(item.status) ? "VIOLATION – PPE missing"
                            : "INCONCLUSIVE – insufficient evidence";
                        itemRow.append(makeElement("strong", "", `${item.item}: ${itemStatus}`));
                        if (item.reason) {
                            itemRow.append(makeElement("span", "", item.reason));
                        }
                        const evidence = [...(item.positive_evidence || []), ...(item.negative_evidence || [])];
                        evidence.forEach((entry) => {
                            itemRow.append(makeElement(
                                "span",
                                "evidence-detail",
                                `${entry.class_name} · ${Number.isFinite(entry.confidence) ? `${(entry.confidence * 100).toFixed(1)}%` : "confidence unavailable"} · box ${Array.isArray(entry.bbox_xyxy) ? entry.bbox_xyxy.join(", ") : "unavailable"}`,
                            ));
                        });
                        itemList.append(itemRow);
                    });
                    article.append(itemList);
                    return article;
                }));
                personList.hidden = false;
            } else {
                assessmentEmpty.textContent = "No person was available for a PPE assessment.";
                assessmentEmpty.hidden = false;
            }

            const violations = Array.isArray(assessment.violation_details)
                ? assessment.violation_details
                : [];
            if (violations.length) {
                violationPanel.hidden = false;
                renderViolationResolutionDetails(violationPanel, violations, record.analysis_id);
            } else if (assessment.status === "completed") {
                violationPanel.hidden = false;
                violationPanel.append(makeElement(
                    "p",
                    "muted-copy",
                    "No confirmed missing-PPE detections are saved for this analysis.",
                ));
            }
        }
    } catch (error) {
        setNotice(detailError, error.message, true);
    }
}

function notifyAnalyticsUpdated() {
    try {
        if ("BroadcastChannel" in window) {
            const channel = new BroadcastChannel("vigilantai-analytics");
            channel.postMessage({ type: "analysis-saved" });
            channel.close();
        }
        localStorage.setItem("vigilantai-analysis-updated", String(Date.now()));
    } catch {
        // Page focus and visibility refreshes remain available if browser storage is disabled.
    }
}

async function initAnalyticsPage() {
    const refreshButton = document.getElementById("refreshAnalytics");
    const applyButton = document.getElementById("applyAnalyticsFilters");
    const startDate = document.getElementById("analyticsStartDate");
    const endDate = document.getElementById("analyticsEndDate");
    const mediaType = document.getElementById("analyticsMediaType");
    const status = document.getElementById("analyticsStatus");
    const detectionClass = document.getElementById("analyticsClass");
    const errorNotice = document.getElementById("analyticsError");
    const documentError = document.getElementById("documentStatsError");
    const libraryNotice = document.getElementById("chartLibraryNotice");
    if (!refreshButton || !applyButton) return;

    const chartInstances = new Map();
    const palette = ["#2563eb", "#0f9d8a", "#f59e0b", "#8b5cf6", "#e84a72"];
    const categoryColors = { helmet: "#2563eb", vest: "#0f9d8a", gloves: "#f59e0b", boots: "#8b5cf6", goggles: "#e84a72" };
    const colorForCategory = (label) => {
        const category = String(label || "").toLowerCase().replace(/^missing\s+/, "").replace(/^safety\s+/, "");
        return categoryColors[category] || palette[0];
    };
    const statusColors = {
        completed: "#20856a",
        failed: "#b64050",
        processing: "#087f8c",
        pending: "#245ea8",
        queued: "#6d5bd0",
    };
    let requestVersion = 0;

    function chartContext(data, detail) {
        const firstDate = data.applied_filters.start_date || data.data_range.first_date || "first saved date";
        const lastDate = data.applied_filters.end_date || data.data_range.last_date || "latest saved date";
        return `${detail} · ${firstDate} to ${lastDate}`;
    }

    function renderChart(name, labels, values, type, context, emptyText, colors, label) {
        chartInstances.get(name)?.destroy();
        chartInstances.delete(name);
        const canvas = document.getElementById(`${name}Chart`);
        const empty = document.getElementById(`${name}Empty`);
        document.getElementById(`${name}Context`).textContent = context;
        const hasData = values.some((value) => Number(value) > 0);
        if (!hasData) {
            canvas.hidden = true;
            empty.textContent = emptyText;
            empty.hidden = false;
            return;
        }
        if (!window.Chart) {
            canvas.hidden = true;
            empty.textContent = "Charts are unavailable because the chart library did not load. Refresh when a network connection is available.";
            empty.hidden = false;
            libraryNotice.hidden = false;
            return;
        }

        empty.hidden = true;
        canvas.hidden = false;
        const isDonut = type === "doughnut";
        const options = {
            responsive: true,
            maintainAspectRatio: false,
            animation: { duration: 250 },
            onHover: (event, elements) => { if (event.native) event.native.target.style.cursor = ["confirmedPpe", "outcome"].includes(name) && elements.length ? "pointer" : "default"; },
            onClick: (_event, elements) => {
                if (!elements.length) return;
                if (name === "outcome") {
                    const outcome = ["confirmed_violation", "no_violation", "needs_review"][elements[0].index];
                    if (outcome) window.location.href = `/reports.html?outcome=${outcome}`;
                    return;
                }
                if (name !== "confirmedPpe") return;
                const category = String(labels[elements[0].index] || "").toLowerCase().replace(/^missing\s+/, "");
                if (["helmet", "vest", "gloves", "goggles", "boots"].includes(category)) {
                    window.location.href = `/reports.html?violations=true&violation_category=${encodeURIComponent(category)}`;
                }
            },
            plugins: {
                legend: {
                    display: isDonut,
                    position: "bottom",
                    labels: { color: "#24466f", padding: 16, usePointStyle: true, pointStyle: "circle", boxWidth: 9, font: { size: 12, weight: "600" } },
                },
                tooltip: {
                    backgroundColor: "#102b4e",
                    titleColor: "#ffffff",
                    bodyColor: "#eaf3ff",
                    padding: 12,
                    cornerRadius: 9,
                    callbacks: {
                        label: (item) => {
                            const value = Number(item.parsed.y ?? item.parsed);
                            if (isDonut) {
                                const total = item.dataset.data.reduce((sum, current) => sum + Number(current || 0), 0);
                                const share = total ? ` (${(value * 100 / total).toFixed(1)}%)` : "";
                                return `${item.label || item.dataset.label}: ${value}${share}`;
                            }
                            return `${item.label || item.dataset.label}: ${value}`;
                        },
                    },
                },
            },
        };
        if (!isDonut) {
            options.scales = {
                x: {
                    ticks: { color: "#43546b", maxRotation: 0, autoSkip: true, font: { size: 13 } },
                    grid: { color: "rgba(90, 112, 139, 0.12)" },
                },
                y: {
                    beginAtZero: true,
                    ticks: { color: "#43546b", precision: 0, font: { size: 13 } },
                    grid: { color: "rgba(90, 112, 139, 0.12)" },
                },
            };
        }
        const dataset = {
            label,
            data: values,
            backgroundColor: colors.length > 1 ? colors : colors[0],
            borderColor: isDonut ? "#ffffff" : colors.length > 1 ? colors : colors[0],
            borderWidth: isDonut ? 2 : 0,
            borderRadius: isDonut ? 0 : 6,
            hoverBorderWidth: 2,
        };
        if (type === "line") {
            dataset.backgroundColor = "rgba(31, 100, 163, 0.12)";
            dataset.borderColor = "#2563eb";
            dataset.borderWidth = 2;
            dataset.fill = true;
            dataset.tension = 0.24;
            dataset.pointRadius = 4;
            dataset.pointHoverRadius = 7;
            dataset.pointBackgroundColor = "#2563eb";
        }
        chartInstances.set(name, new Chart(canvas, { type, data: { labels, datasets: [dataset] }, options }));
    }

    function refreshClassOptions(classes) {
        const current = detectionClass.value;
        const previousClasses = [...detectionClass.options].slice(1).map((option) => option.value);
        const options = [...new Set([...previousClasses, ...classes])].sort((left, right) => left.localeCompare(right));
        detectionClass.replaceChildren(new Option("All classes", ""));
        options.forEach((className) => detectionClass.add(new Option(className, className)));
        detectionClass.value = current;
    }

    async function load() {
        if (startDate.value && endDate.value && startDate.value > endDate.value) {
            setNotice(errorNotice, "Start date must be on or before end date.", true);
            return;
        }
        const currentRequest = ++requestVersion;
        const query = new URLSearchParams();
        if (startDate.value) query.set("start_date", startDate.value);
        if (endDate.value) query.set("end_date", endDate.value);
        if (mediaType.value) query.set("media_type", mediaType.value);
        if (status.value) query.set("status", status.value);
        if (detectionClass.value) query.set("detection_class", detectionClass.value);

        refreshButton.disabled = true;
        applyButton.disabled = true;
        setNotice(errorNotice, "");
        try {
            const [analyticsResult, documentResult] = await Promise.allSettled([
                requestJson(`/api/analytics?${query}`),
                requestJson("/api/knowledge/stats"),
            ]);
            if (currentRequest !== requestVersion) return;
            if (analyticsResult.status === "rejected") throw analyticsResult.reason;
            const data = analyticsResult.value;
            if (documentResult.status === "fulfilled") {
                const documentStats = documentResult.value;
                document.getElementById("metricDocuments").textContent = documentStats.total_documents ?? "Unavailable";
                document.getElementById("metricIndexedDocuments").textContent = documentStats.indexed_documents ?? "Unavailable";
                document.getElementById("metricDocumentChunks").textContent = documentStats.total_chunks ?? "Unavailable";
                document.getElementById("documentStatsContext").textContent =
                    `All-time totals for this account · vector store ${documentStats.vector_db_status || "status unavailable"}`;
                setNotice(documentError, "");
            } else {
                ["metricDocuments", "metricIndexedDocuments", "metricDocumentChunks"].forEach((id) => {
                    document.getElementById(id).textContent = "Unavailable";
                });
                document.getElementById("documentStatsContext").textContent = "Saved document statistics are unavailable.";
                setNotice(documentError, documentResult.reason?.message || "Document statistics could not be loaded.", true);
            }
            refreshClassOptions(data.available_detection_classes || []);
            document.getElementById("metricAnalyses").textContent = data.completed_analyses;
            document.getElementById("metricConfirmedViolations").textContent = data.confirmed_violation_count;
            document.getElementById("metricNoViolation").textContent = data.no_violation_analysis_count ?? 0;
            document.getElementById("metricNeedsReview").textContent = data.needs_review_analysis_count ?? 0;
            document.getElementById("metricPendingViolations").textContent = `${data.pending_violation_count ?? "Unavailable"} pending resolution`;
            document.getElementById("metricResolvedViolations").textContent = data.resolution_tracking_available
                ? (data.resolved_violation_count ?? 0)
                : "Unavailable";
            document.getElementById("metricCompliance").textContent = data.configured_ppe_score_percent === null || data.configured_ppe_score_percent === undefined
                ? "No scored people"
                : `${data.configured_ppe_score_percent}%`;
            document.getElementById("metricPeople").textContent = data.total_people_detected ?? "Unavailable";
            document.getElementById("metricAssessments").textContent = data.assessed_analyses_count ?? "Unavailable";
            document.getElementById("metricScoredPeople").textContent = data.scored_person_count ?? "Unavailable";
            document.getElementById("analyticsFilterSummary").textContent =
                `${data.filtered_analysis_count} matching saved analyses · ${data.completed_analyses} completed · ${data.failed_analyses} failed`;
            libraryNotice.hidden = Boolean(window.Chart);

            const completedContext = `${data.completed_analyses} completed analyses`;
            renderChart(
                "class",
                data.ppe_class_distribution.map((item) => item.label),
                data.ppe_class_distribution.map((item) => item.count),
                "bar",
                chartContext(data, `${data.ppe_detection_count} PPE detections across ${completedContext}`),
                "No matching saved PPE detections for these filters.",
                data.ppe_class_distribution.map((item) => colorForCategory(item.label)),
                "Detections",
            );
            renderChart(
                "confirmedPpe",
                data.violation_distribution.map((item) => item.label),
                data.violation_distribution.map((item) => item.count),
                "bar",
                chartContext(data, `${data.confirmed_violation_count || 0} confirmed PPE violations in saved assessments`),
                data.assessed_analyses_count > 0
                    ? "No confirmed PPE violations in saved assessments."
                    : "No saved safety assessments are available.",
                data.violation_distribution.map((item) => colorForCategory(item.label)),
                "Confirmed violations",
            );
            renderChart(
                "outcome",
                ["Confirmed Violation", "No Violation", "Needs Review"],
                [data.confirmed_violation_analysis_count || 0, data.no_violation_analysis_count || 0, data.needs_review_analysis_count || 0],
                "doughnut",
                chartContext(data, `${data.completed_analyses} completed assessments · Needs Review is excluded from both final outcomes`),
                "No completed assessment outcomes.",
                ["#c74352", "#20856a", "#d28a18"],
                "Completed assessments",
            );
            renderChart(
                "activity",
                data.activity.map((item) => item.date),
                data.activity.map((item) => item.count),
                "line",
                chartContext(data, `${completedContext}; dates shown only where saved analyses exist`),
                "No completed analyses in this date range.",
                ["#2563eb"],
                "Completed analyses",
            );
            renderChart(
                "media",
                data.media_distribution.map((item) => item.label === "image" ? "Images" : "Videos"),
                data.media_distribution.map((item) => item.count),
                "doughnut",
                chartContext(data, `${data.images_analyzed} images · ${data.videos_analyzed} videos`),
                "No completed image or video analyses for these filters.",
                ["#2563eb", "#0f9d8a"],
                "Completed analyses",
            );
            renderChart(
                "status",
                data.status_distribution.map((item) => item.label),
                data.status_distribution.map((item) => item.count),
                "doughnut",
                chartContext(data, `${data.filtered_analysis_count} records; pending/processing included when saved`),
                "No saved analysis records match these filters.",
                data.status_distribution.map((item) => statusColors[item.label] || "#9aa9a7"),
                "Saved analyses",
            );
            renderChart(
                "confidence",
                data.confidence_histogram.map((item) => item.label),
                data.confidence_histogram.map((item) => item.count),
                "bar",
                chartContext(data, `${data.confidence_sample_count} saved detection confidence scores`),
                "No saved confidence scores for these filters.",
                ["#8b5cf6"],
                "Detections",
            );
        } catch (error) {
            setNotice(errorNotice, error.message, true);
        } finally {
            if (currentRequest === requestVersion) {
                refreshButton.disabled = false;
                applyButton.disabled = false;
            }
        }
    }

    [startDate, endDate, mediaType, status, detectionClass].forEach((control) => {
        control.addEventListener("change", load);
    });
    applyButton.addEventListener("click", load);
    refreshButton.addEventListener("click", load);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) load();
    });
    window.addEventListener("focus", load);
    if ("BroadcastChannel" in window) {
        const channel = new BroadcastChannel("vigilantai-analytics");
        channel.addEventListener("message", (event) => {
            if (["analysis-saved", "violation-resolution-updated"].includes(event.data?.type)) load();
        });
    }
    window.addEventListener("storage", (event) => {
        if (event.key === "vigilantai-analysis-updated") load();
    });
    await load();
}

async function initSettingsPage() {
    const profile = VigilantAuth.getUserProfile() || {};
    document.getElementById("settingsName").textContent = profile.name || "Not provided";
    document.getElementById("settingsEmail").textContent = profile.email || "Not provided";
    document.getElementById("settingsRole").textContent = profile.role === "admin" ? "Administrator" : "Workspace member";

    const checks = await Promise.allSettled([
        requestJson("/api/auth/status"),
        requestJson("/api/knowledge/stats"),
        requestJson("/api/health"),
    ]);
    const authStatus = checks[0].status === "fulfilled" ? checks[0].value : null;
    const knowledgeStats = checks[1].status === "fulfilled" ? checks[1].value : null;
    const health = checks[2].status === "fulfilled" ? checks[2].value : null;
    document.getElementById("settingsAuthState").textContent = authStatus?.auth_enabled ? "Connected" : "Unavailable";
    document.getElementById("settingsVectorState").textContent = knowledgeStats?.vector_db_status || "Unavailable";
    document.getElementById("settingsModelState").textContent = health?.detection?.available ? "Available" : "Unavailable";
}

function renderPolicyResults(data, container, originalPreviewUrl) {
    container.replaceChildren();

    // 1. Header & Summary Meta
    const headerDiv = makeElement("div", "policy-results-header");
    const titleDiv = document.createElement("div");
    titleDiv.append(
        makeElement("p", "kicker", "EVIDENCE & POLICY SYNTHESIS"),
        makeElement("h2", "", "Visual Policy Analysis Results")
    );
    const badgeRow = makeElement("div", "policy-badge-row");
    badgeRow.append(
        makeElement("span", "policy-badge", `Analysis ID: ${data.analysis_id ? String(data.analysis_id).slice(0, 10) : "Unavailable"}`),
        makeElement("span", "policy-badge", `Zone: ${data.zone || "Not specified"}`),
        makeElement("span", "policy-badge", `Model: ${data.model_name || data.model || "Unavailable"}`),
        makeElement("span", "policy-badge", `PPE rules: ${(data.safety_assessment || {}).status || "Unavailable"}`)
    );
    headerDiv.append(titleDiv, badgeRow);

    // 2. Image Comparison
    const imgGrid = makeElement("div", "image-compare-grid");

    const origCard = makeElement("div", "image-compare-card");
    const origHeader = document.createElement("header");
    origHeader.append(makeElement("h4", "", "Uploaded Source Image"));
    const origImg = document.createElement("img");
    origImg.src = originalPreviewUrl;
    origImg.alt = "Uploaded workplace image";
    origCard.append(origHeader, origImg);

    const annotCard = makeElement("div", "image-compare-card");
    const annotHeader = document.createElement("header");
    annotHeader.append(makeElement("h4", "", "YOLOv8 Detection Annotation"));
    const annotImg = document.createElement("img");
    annotImg.alt = "Workplace image annotated with PPE detections";
    annotCard.append(annotHeader, annotImg);

    const downloadBtn = makeElement("button", "button button-muted", "Download Annotated Image");
    downloadBtn.type = "button";
    downloadBtn.disabled = true;

    const annotUrl = data.annotated_image_url || data.annotated_url;
    if (annotUrl) {
        loadAuthenticatedMedia(annotImg, annotUrl)
            .then((objectUrl) => {
                downloadBtn.disabled = !objectUrl;
                downloadBtn.addEventListener("click", () => {
                    downloadAuthenticatedMedia(annotImg, `annotated-${data.analysis_id || "policy"}.jpg`);
                });
            })
            .catch((err) => {
                console.warn("Failed to load annotated image:", err);
                annotCard.append(makeElement("p", "muted-copy", `Could not load the protected annotated image: ${err.message}`));
            });
        annotCard.append(downloadBtn);
    } else {
        annotCard.append(makeElement("p", "muted-copy", "Annotated image preview unavailable."));
    }

    imgGrid.append(origCard, annotCard);

    // 3. Vision Detections & Safety Rules
    const visionSection = document.createElement("div");
    visionSection.append(
        makeElement("p", "kicker", "COMPUTER VISION DETECTIONS"),
        makeElement("h3", "", `Model Detections (${(data.detections || []).length})`)
    );

    const detectionsList = makeElement("ul", "policy-detections-list");
    if ((data.detections || []).length) {
        data.detections.forEach((det) => {
            const conf = Number(det.confidence);
            const confStr = Number.isFinite(conf) ? `${(conf * 100).toFixed(1)}%` : "conf. N/A";
            const isNegative = det.class_name && det.class_name.startsWith("no_");
            const pill = makeElement("li", isNegative ? "detection-pill pill-violation" : "detection-pill", `${det.class_name || "Unknown"}: ${confStr}`);
            detectionsList.append(pill);
        });
    } else {
        detectionsList.append(makeElement("li", "muted-copy", "No PPE or person classes detected in this image."));
    }
    visionSection.append(detectionsList);

    // Person-wise safety assessments
    const assessment = data.safety_assessment || {};
    const people = Array.isArray(assessment.person_assessments) ? assessment.person_assessments : [];
    const configuredItems = data.configured_required_items || assessment.configured_required_items || assessment.required_items || [];
    const configuredItemsStr = Array.isArray(configuredItems) && configuredItems.length ? configuredItems.join(", ") : "not available";
    const scoreLabel = data.score_label || assessment.score_label || "Configured PPE Assessment Score";

    const peopleHeader = makeElement("h3", "", `Person-Wise Assessment (${people.length})`);
    peopleHeader.style.marginTop = "20px";
    visionSection.append(peopleHeader);

    const scoringNotice = makeElement(
        "div",
        "policy-scoring-notice",
        `Assessment Scope: Evaluated exclusively against configured required PPE items (${configuredItemsStr}). A score of 100% indicates that all currently configured items had sufficient positive visual evidence in the image; it does not mean that every workplace or regulatory policy requirement was satisfied.`
    );
    scoringNotice.style.background = "rgba(45, 127, 249, 0.08)";
    scoringNotice.style.border = "1px solid rgba(45, 127, 249, 0.25)";
    scoringNotice.style.borderRadius = "6px";
    scoringNotice.style.padding = "10px 14px";
    scoringNotice.style.margin = "10px 0 16px 0";
    scoringNotice.style.fontSize = "0.85rem";
    scoringNotice.style.color = "#405168";
    scoringNotice.style.lineHeight = "1.4";
    visionSection.append(scoringNotice);

    if (people.length) {
        const personGrid = makeElement("div", "person-safety-list");
        people.forEach((person) => {
            const card = makeElement("article", "person-safety-card");
            const cardHeader = document.createElement("div");
            cardHeader.style.display = "flex";
            cardHeader.style.justifyContent = "space-between";
            cardHeader.style.alignItems = "center";
            cardHeader.style.marginBottom = "8px";

            const pId = makeElement("strong", "", person.person_id || "Person");
            const rawRisk = person.risk_level || "unconfirmed";
            const riskLabel = rawRisk === "insufficient_data" ? "INCONCLUSIVE" : `${rawRisk} Risk`;
            const riskBadge = makeElement("span", `risk-tag risk-${rawRisk}`, riskLabel);
            cardHeader.append(pId, riskBadge);

            const personConfiguredItems = person.configured_items || configuredItems;
            const personItemsStr = Array.isArray(personConfiguredItems) && personConfiguredItems.length
                ? personConfiguredItems.join(", ")
                : configuredItemsStr;

            const scoreText = Number.isFinite(person.safety_score)
                ? `${scoreLabel}: ${Number(person.safety_score).toFixed(1)}% (Assessed items: ${personItemsStr})`
                : `${scoreLabel}: Not scored — one or more PPE items are inconclusive: ${personItemsStr}`;
            const scoreP = makeElement("p", "muted-copy", scoreText);
            scoreP.style.fontWeight = "600";
            scoreP.style.color = Number.isFinite(person.safety_score) ? "var(--text-primary, #e2e8f0)" : "var(--text-muted, #64748b)";

            const itemsList = document.createElement("ul");
            (person.all_supported_items || person.assessed_items || []).forEach((item) => {
                const li = document.createElement("li");
                const statusLabel = item.status === "present" ? "SAFE – PPE detected"
                    : ["missing", "explicitly_missing"].includes(item.status) ? "VIOLATION – PPE missing"
                    : "INCONCLUSIVE – insufficient evidence";

                li.append(makeElement("strong", "", `${item.item}: ${statusLabel}`));
                itemsList.append(li);
            });

            card.append(cardHeader, scoreP, itemsList);
            personGrid.append(card);
        });
        visionSection.append(personGrid);
    } else {
        visionSection.append(makeElement("p", "muted-copy", "No person was available for a PPE assessment."));
    }

    const violationSection = document.createElement("section");
    violationSection.className = "person-violations";
    const violationDetails = Array.isArray(assessment.violation_details) ? assessment.violation_details : [];
    violationSection.append(
        makeElement("h3", "", `Explicit Violation Details (${violationDetails.length})`)
    );
    if (violationDetails.length) {
        const violationList = document.createElement("ul");
        violationDetails.forEach((violation) => {
            const confidence = Number(violation.confidence);
            const confidenceLabel = Number.isFinite(confidence)
                ? `${(confidence * 100).toFixed(1)}%`
                : "confidence unavailable";
            const item = document.createElement("li");
            item.append(makeElement(
                "strong",
                "",
                `${violation.person_id || "Person"} · ${violation.class_name || "Explicit negative PPE detection"}`
            ));
            item.append(makeElement(
                "span",
                "",
                `${violation.item || "PPE item"} marked missing by explicit model signal · ${confidenceLabel}`
            ));
            violationList.append(item);
        });
        violationSection.append(violationList);
    } else {
        violationSection.append(makeElement(
            "p",
            "muted-copy",
            "No explicit negative PPE detections were associated with a person. This does not establish overall workplace compliance."
        ));
    }
    visionSection.append(violationSection);

    // 4. Generated Policy-Aware Answer
    const answerSection = document.createElement("div");
    answerSection.append(
        makeElement("p", "kicker", "AI SAFETY POLICY SYNTHESIS"),
        makeElement("h3", "", "Policy-Aware Reasoning & Corrective Actions")
    );

    const rawAnswer = data.generated_answer || data.answer || "No synthesis generated.";
    const directAnswerMatch = rawAnswer.match(/^\s*###\s*1\.\s*Direct Answer\s*\n([\s\S]*?)(?=\n\s*###\s*|$)/i);
    const directAnswer = (data.visual_summary || {}).direct_answer || (directAnswerMatch && directAnswerMatch[1].trim()) || "The supplied visual and policy evidence does not provide a concise direct answer. See the evidence and limitations below.";
    const directSection = makeElement("section", "policy-direct-answer");
    directSection.append(makeElement("h3", "", "Direct Answer"));
    const directBody = makeElement("div", "policy-answer-box");
    renderAssistantMarkdown(directBody, directAnswer);
    directSection.append(directBody);
    const synthesis = directAnswerMatch ? rawAnswer.replace(directAnswerMatch[0], "").trim() : rawAnswer;
    const answerBox = makeElement("div", "policy-answer-box");
    renderAssistantMarkdown(answerBox, synthesis);
    answerSection.append(answerBox);

    // 5. Zone classification and retrieved policy sources
    const sourcesSection = document.createElement("div");
    const sources = data.retrieved_sources || data.sources || [];
    const zoneEvaluation = data.zone_relevance || {};
    const sourceClass = (source) => source.zone_relevance === "exact_zone_match"
        ? "zone_match"
        : (source.zone_relevance || "zone_not_specified");
    const confirmedCount = sources.filter((source) => sourceClass(source) === "zone_match").length;
    const mismatchCount = sources.filter((source) => sourceClass(source) === "zone_mismatch").length;
    const unspecifiedCount = sources.filter((source) => sourceClass(source) === "zone_not_specified").length;
    const zonePanel = makeElement("section", "zone-relevance-panel");
    zonePanel.append(
        makeElement("p", "kicker", "ZONE POLICY RELEVANCE"),
        makeElement("h3", "", `Overall: ${(zoneEvaluation.classification || data.zone_policy_relevance || "zone_not_specified").replaceAll("_", " ")}`),
        makeElement("p", "muted-copy", zoneEvaluation.summary || "Zone applicability was not established.")
    );
    const zoneCounts = makeElement("div", "policy-badge-row");
    zoneCounts.append(
        makeElement("span", "zone-class-badge zone-match", `Confirmed zone match · ${confirmedCount}`),
        makeElement("span", "zone-class-badge zone-mismatch", `Different zone · ${mismatchCount}`),
        makeElement("span", "zone-class-badge zone-unspecified", `Zone unspecified · ${unspecifiedCount}`)
    );
    zonePanel.append(zoneCounts);
    sourcesSection.append(
        makeElement("p", "kicker", "DOCUMENT INTELLIGENCE SOURCES"),
        makeElement("h3", "", `Retrieved Policy References (${sources.length})`)
    );

    if (sources.length) {
        const sourcesGrid = makeElement("div", "policy-sources-grid");
        sources.forEach((src) => {
            const card = makeElement("div", "source-card");
            if (src.citation) card.id = `source-${src.citation}`;
            if (src.citation) card.append(makeElement("span", "assistant-citation", `[${src.citation}]`));
            card.append(makeElement("strong", "", src.filename || "Unknown document"));
            const classification = sourceClass(src);
            const labels = {
                zone_match: "Confirmed zone match",
                zone_mismatch: "Different zone · not confirmed here",
                zone_not_specified: "Zone not specified · unverified",
            };
            card.append(makeElement(
                "span",
                `zone-class-badge ${classification === "zone_match" ? "zone-match" : classification === "zone_mismatch" ? "zone-mismatch" : "zone-unspecified"}`,
                labels[classification] || labels.zone_not_specified
            ));

            const metaParts = [];
            if (src.page !== null && src.page !== undefined && String(src.page).trim()) {
                metaParts.push(`Page: ${src.page}`);
            }
            if (src.section_heading) {
                metaParts.push(`Section: ${src.section_heading}`);
            }
            if (src.repository) metaParts.push(`Repository: ${src.repository}`);
            if (src.category) metaParts.push(`Category: ${src.category}`);
            if (metaParts.length) {
                card.append(makeElement("span", "source-meta", metaParts.join(" · ")));
            }

            const sim = Number(src.similarity);
            const simStr = Number.isFinite(sim) ? `Relevance: ${(sim * 100).toFixed(1)}%` : "Relevance: N/A";
            card.append(makeElement("span", "similarity-badge", simStr));
            if (src.text) card.append(makeElement("p", "source-passage-text", src.text));
            sourcesGrid.append(card);
        });
        sourcesSection.append(sourcesGrid, zonePanel);
    } else {
        zonePanel.append(makeElement("p", "muted-copy", "No retrieved sources can be confirmed or mismatched for a specific zone."));
        sourcesSection.append(zonePanel);
        const emptySources = makeElement("div", "panel");
        emptySources.style.padding = "16px";
        emptySources.style.background = "#fafcff";
        emptySources.append(
            makeElement("strong", "", "No Policy Documents Retrieved"),
            makeElement("p", "muted-copy", "No matching safety policies were found in the knowledge base for this query and repository scope. The AI reasoning reflects this absence.")
        );
        sourcesSection.append(emptySources);
    }

    const visualSummary = data.visual_summary || {};
    const summarySection = makeElement("section", "policy-summary-section");
    summarySection.append(makeElement("p", "kicker", "ANALYSIS SUMMARY"), makeElement("h3", "", "Key Findings"));
    const summaryGrid = makeElement("div", "policy-summary-grid");
    const summaryCards = [
        ["Unique people", visualSummary.unique_person_count ?? (data.safety_assessment || {}).unique_person_count ?? "Unavailable"],
        ["Explicit violations", visualSummary.explicit_violation_count ?? ((data.safety_assessment || {}).violation_details || []).length],
        ["Retrieved passages", (data.retrieved_sources || data.sources || []).length],
    ];
    summaryCards.forEach(([label, value]) => {
        const card = makeElement("div", "policy-summary-card");
        card.append(makeElement("span", "", label), makeElement("strong", "", String(value)));
        summaryGrid.append(card);
    });
    summarySection.append(summaryGrid);
    container.append(headerDiv, directSection, imgGrid, summarySection, visionSection, violationSection, answerSection, sourcesSection);
}

async function initVisualPolicyPage() {
    const fileInput = document.getElementById("policyFileInput");
    const dropzone = document.getElementById("policyDropzone");
    const chooseBtn = document.getElementById("policyChooseBtn");
    const clearBtn = document.getElementById("policyClearBtn");
    const analyzeBtn = document.getElementById("policyAnalyzeBtn");
    const uploadPrompt = document.getElementById("policyUploadPrompt");
    const fileInfo = document.getElementById("policyFileInfo");
    const fileName = document.getElementById("policyFileName");
    const fileSize = document.getElementById("policyFileSize");
    const imagePreview = document.getElementById("policyImagePreview");
    const zoneInput = document.getElementById("policyZone");
    const questionInput = document.getElementById("policyQuestion");
    const topKInput = document.getElementById("policyTopK");
    const repoSelect = document.getElementById("policyRepository");
    const catSelect = document.getElementById("policyCategory");
    const progressWrap = document.getElementById("policyProgressWrap");
    const progressLabel = document.getElementById("policyProgressLabel");
    const message = document.getElementById("policyMessage");
    const resultsPanel = document.getElementById("policyResults");

    let policySelectedFile = null;
    let policyPreviewUrl = null;
    let policySubmitting = false;

    try {
        const repoResp = await requestJson("/api/repositories");
        const repos = repoResp.repositories || [];
        repos.forEach((repo) => {
            const opt = document.createElement("option");
            opt.value = repo.repository_id;
            opt.textContent = repo.name;
            repoSelect.append(opt);
        });
    } catch (err) {
        console.warn("Could not load repositories:", err);
    }

    function releasePreview() {
        if (policyPreviewUrl) URL.revokeObjectURL(policyPreviewUrl);
        policyPreviewUrl = null;
    }

    function resetForm() {
        policySelectedFile = null;
        if (fileInput) fileInput.value = "";
        releasePreview();
        if (fileInfo) fileInfo.hidden = true;
        if (uploadPrompt) uploadPrompt.hidden = false;
        if (imagePreview) {
            imagePreview.hidden = true;
            imagePreview.removeAttribute("src");
        }
        if (analyzeBtn) analyzeBtn.disabled = true;
        if (progressWrap) {
            progressWrap.hidden = true;
            progressWrap.classList.remove("loading");
        }
        setNotice(message, "");
        if (resultsPanel) {
            resultsPanel.hidden = true;
            resultsPanel.replaceChildren();
        }
    }

    function handleFile(file) {
        if (!file || policySubmitting) return;
        setNotice(message, "");
        if (resultsPanel) {
            resultsPanel.hidden = true;
            resultsPanel.replaceChildren();
        }
        const ext = file.name.split(".").pop().toLowerCase();

        if (VIDEO_EXTENSIONS.has(ext) || (file.type && file.type.startsWith("video/"))) {
            resetForm();
            setNotice(message, "Video files are not supported for visual policy analysis. Please upload an image (JPG, PNG, WEBP).", true);
            return;
        }

        if (!IMAGE_EXTENSIONS.has(ext)) {
            resetForm();
            setNotice(message, "Unsupported file format. Please upload a JPG, JPEG, PNG, or WEBP image.", true);
            return;
        }

        if (file.size === 0) {
            resetForm();
            setNotice(message, "The selected file is empty.", true);
            return;
        }

        if (file.size > MAX_FILE_SIZE) {
            resetForm();
            setNotice(message, "File size exceeds the 50 MB limit.", true);
            return;
        }

        releasePreview();
        policySelectedFile = file;
        policyPreviewUrl = URL.createObjectURL(file);

        if (uploadPrompt) uploadPrompt.hidden = true;
        if (fileInfo) fileInfo.hidden = false;
        if (fileName) fileName.textContent = file.name;
        if (fileSize) fileSize.textContent = formatSize(file.size);
        if (imagePreview) {
            imagePreview.src = policyPreviewUrl;
            imagePreview.hidden = false;
        }
        if (analyzeBtn) analyzeBtn.disabled = false;
    }

    chooseBtn?.addEventListener("click", () => {
        if (!policySubmitting) fileInput?.click();
    });

    fileInput?.addEventListener("change", () => {
        if (fileInput.files.length) handleFile(fileInput.files[0]);
    });

    clearBtn?.addEventListener("click", () => {
        resetForm();
        if (zoneInput) zoneInput.value = "";
        if (questionInput) questionInput.value = "";
        if (topKInput) topKInput.value = "5";
        if (repoSelect) repoSelect.value = "";
        if (catSelect) catSelect.value = "";
    });

    dropzone?.addEventListener("click", (e) => {
        if (e.target.closest("button, input") || policySubmitting) return;
        fileInput?.click();
    });

    dropzone?.addEventListener("keydown", (event) => {
        if ((event.key === "Enter" || event.key === " ") && !policySubmitting) {
            event.preventDefault();
            fileInput?.click();
        }
    });

    dropzone?.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("drag-over");
    });

    dropzone?.addEventListener("dragleave", () => {
        dropzone.classList.remove("drag-over");
    });

    dropzone?.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag-over");
        if (e.dataTransfer?.files?.length) handleFile(e.dataTransfer.files[0]);
    });

    document.getElementById("policyForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!policySelectedFile || policySubmitting) return;

        const topKVal = parseInt(topKInput?.value, 10);
        if (Number.isNaN(topKVal) || topKVal < 1 || topKVal > 10) {
            setNotice(message, "Top K must be an integer between 1 and 10.", true);
            return;
        }

        policySubmitting = true;
        if (analyzeBtn) analyzeBtn.disabled = true;
        if (clearBtn) clearBtn.disabled = true;
        if (chooseBtn) chooseBtn.disabled = true;
        if (progressWrap) {
            progressWrap.hidden = false;
            progressWrap.classList.add("loading");
        }
        if (progressLabel) progressLabel.textContent = "Analyzing image with YOLOv8 & retrieving matching safety policies...";
        setNotice(message, "");
        if (resultsPanel) {
            resultsPanel.hidden = true;
            resultsPanel.replaceChildren();
        }

        const formData = new FormData();
        formData.append("file", policySelectedFile);
        if (zoneInput?.value?.trim()) formData.append("zone", zoneInput.value.trim());
        if (questionInput?.value?.trim()) formData.append("question", questionInput.value.trim());
        formData.append("top_k", topKVal);
        if (repoSelect?.value) formData.append("repository_id", repoSelect.value);
        if (catSelect?.value) formData.append("category", catSelect.value);

        try {
            const data = await requestJson("/api/analyze-with-policy", {
                method: "POST",
                body: formData,
            });
            if (data.generation_status === "failed") {
                const error = new Error(data.detail || "AI generation failed. No completed analysis was returned.");
                error.status = 502;
                throw error;
            }

            if (resultsPanel) {
                renderPolicyResults(data, resultsPanel, policyPreviewUrl);
                resultsPanel.hidden = false;
                resultsPanel.scrollIntoView({ behavior: "smooth", block: "start" });
            }
            notifyAnalyticsUpdated();
        } catch (err) {
            setNotice(message, policyRequestErrorMessage(err), true);
        } finally {
            policySubmitting = false;
            if (progressWrap) {
                progressWrap.hidden = true;
                progressWrap.classList.remove("loading");
            }
            if (analyzeBtn) analyzeBtn.disabled = !policySelectedFile;
            if (clearBtn) clearBtn.disabled = false;
            if (chooseBtn) chooseBtn.disabled = false;
        }
    });
}

function appendAssistantInlineMarkdown(parent, text) {
    const tokenPattern = /(?<!\\)(\*\*[^*]+\*\*|__[^_]+__|~~[^~]+~~|`[^`]+`|\*[^*\n]+\*|_[^_\n]+_|\[[^\]]+\]\((?:https?:\/\/)[^\s)]+(?:\s+"[^"]*")?\)|\[S\d+\])/g;
    const tokens = text.matchAll(tokenPattern);
    let cursor = 0;
    const unescape = (value) => value.replace(/\\([\\|`*_~])/g, "$1");
    for (const match of tokens) {
        if (match.index > cursor) parent.append(document.createTextNode(unescape(text.slice(cursor, match.index))));
        const token = match[0];
        let node;
        if (/^\*\*|^__/.test(token)) {
            node = document.createElement("strong");
            node.textContent = token.slice(2, -2);
        } else if (/^~~/.test(token)) {
            node = document.createElement("del");
            node.textContent = token.slice(2, -2);
        } else if (token.startsWith("`")) {
            node = document.createElement("code");
            node.textContent = token.slice(1, -1);
        } else if (token.startsWith("[") && /^\[S\d+\]$/.test(token)) {
            node = document.createElement("a");
            node.className = "assistant-citation";
            node.href = `#source-${token.slice(1, -1)}`;
            node.textContent = token;
        } else if (token.startsWith("[")) {
            const parsed = token.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)(?:\s+"[^"]*")?\)$/);
            if (parsed) {
                node = document.createElement("a");
                node.textContent = parsed[1];
                node.href = parsed[2];
                node.target = "_blank";
                node.rel = "noopener noreferrer";
            }
        } else {
            node = document.createElement("em");
            node.textContent = token.slice(1, -1);
        }
        if (node) parent.append(node);
        else parent.append(document.createTextNode(unescape(token)));
        cursor = match.index + token.length;
    }
    if (cursor < text.length) parent.append(document.createTextNode(unescape(text.slice(cursor))));
}

function splitAssistantTableRow(line) {
    let value = line.trim();
    if (value.startsWith("|") && !value.startsWith("\\|")) value = value.slice(1);
    if (value.endsWith("|") && !value.endsWith("\\|")) value = value.slice(0, -1);
    const cells = [];
    let cell = "";
    let escaped = false;
    for (const char of value) {
        if (escaped) {
            cell += char === "|" ? "|" : `\\${char}`;
            escaped = false;
        } else if (char === "\\") escaped = true;
        else if (char === "|") { cells.push(cell.trim()); cell = ""; }
        else cell += char;
    }
    if (escaped) cell += "\\";
    cells.push(cell.trim());
    return cells;
}

function renderAssistantMarkdown(container, markdown) {
    // Build a safe DOM tree from a deliberately small Markdown subset. Raw HTML is always text.
    container.replaceChildren();
    const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
    const isTableDivider = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
    const isList = (line) => /^\s*(?:[-*+]\s+|\d+[.)]\s+)/.test(line);
    let index = 0;
    while (index < lines.length) {
        const line = lines[index];
        if (!line.trim()) { index += 1; continue; }
        const heading = line.match(/^\s*(#{1,6})\s+(.+?)\s*#*\s*$/);
        if (heading) {
            const node = document.createElement(`h${heading[1].length}`);
            appendAssistantInlineMarkdown(node, heading[2]);
            container.append(node);
            index += 1;
            continue;
        }
        if (/^\s*(?:---+|___+|\*\*\*+)\s*$/.test(line)) {
            container.append(document.createElement("hr"));
            index += 1;
            continue;
        }
        if (line.includes("|") && index + 1 < lines.length && isTableDivider(lines[index + 1])) {
            const headers = splitAssistantTableRow(line);
            const table = document.createElement("table");
            const thead = document.createElement("thead");
            const headRow = document.createElement("tr");
            headers.forEach((cell) => { const th = document.createElement("th"); appendAssistantInlineMarkdown(th, cell); headRow.append(th); });
            thead.append(headRow);
            table.append(thead);
            index += 2;
            const tbody = document.createElement("tbody");
            while (index < lines.length && lines[index].includes("|") && lines[index].trim()) {
                const row = document.createElement("tr");
                splitAssistantTableRow(lines[index]).forEach((cell) => { const td = document.createElement("td"); appendAssistantInlineMarkdown(td, cell); row.append(td); });
                tbody.append(row);
                index += 1;
            }
            table.append(tbody);
            container.append(table);
            continue;
        }
        if (isList(line)) {
            const ordered = /^\s*\d+[.)]\s+/.test(line);
            const list = document.createElement(ordered ? "ol" : "ul");
            while (index < lines.length && isList(lines[index]) && /^\s*\d+[.)]\s+/.test(lines[index]) === ordered) {
                const item = lines[index].replace(/^\s*(?:[-*+]\s+|\d+[.)]\s+)/, "");
                const li = document.createElement("li");
                appendAssistantInlineMarkdown(li, item);
                list.append(li);
                index += 1;
            }
            container.append(list);
            continue;
        }
        const paragraph = document.createElement("p");
        while (index < lines.length && lines[index].trim() && !/^\s*#{1,6}\s+/.test(lines[index]) && !isList(lines[index]) && !/^\s*(?:---+|___+|\*\*\*+)\s*$/.test(lines[index]) && !(lines[index].includes("|") && index + 1 < lines.length && isTableDivider(lines[index + 1]))) {
            if (paragraph.childNodes.length) paragraph.append(document.createElement("br"));
            appendAssistantInlineMarkdown(paragraph, lines[index]);
            index += 1;
        }
        container.append(paragraph);
    }
}

function renderAssistantSources(container, sources) {
    const section = document.createElement("section");
    section.className = "assistant-section assistant-sources-section";
    const title = document.createElement("h2");
    title.textContent = "Retrieved Document Passages";
    section.append(title);
    if (!sources || !sources.length) {
        const empty = document.createElement("p");
        empty.className = "assistant-empty-state";
        empty.textContent = "No relevant passages were retrieved. The uploaded documents do not provide enough information to confirm a policy answer.";
        section.append(empty);
        container.append(section);
        return;
    }
    const groups = new Map();
    sources.forEach((source) => {
        const key = JSON.stringify([source.filename ?? null, source.page ?? null]);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(source);
    });
    groups.forEach((passages) => {
        const first = passages[0];
        const group = document.createElement("article");
        group.className = "assistant-source-group";
        const heading = document.createElement("h3");
        const rawTitle = first.title || first.filename || "";
        const cleanTitle = (rawTitle && rawTitle !== "None" && rawTitle !== "undefined" && !rawTitle.includes("****"))
            ? rawTitle
            : (first.filename || "Workplace Safety Document");
        heading.textContent = cleanTitle;
        const location = document.createElement("p");
        location.className = "assistant-source-location";
        const pageText = first.page !== null && first.page !== undefined ? `Page ${first.page}` : "Page not specified";
        const fileText = (first.filename && first.filename !== cleanTitle) ? ` · File: ${first.filename}` : "";
        location.textContent = `${pageText}${fileText}`;
        group.append(heading, location);
        passages.forEach((source) => {
            const passage = document.createElement("div");
            passage.className = "assistant-passage";
            if (source.citation) passage.id = `source-${source.citation}`;
            const meta = document.createElement("div");
            meta.className = "assistant-passage-meta";
            if (source.citation) {
                const citation = document.createElement("span");
                citation.className = "assistant-citation";
                citation.textContent = `[${source.citation}]`;
                meta.append(citation);
            }
            if (source.section_heading) {
                const sectionHeading = document.createElement("strong");
                sectionHeading.textContent = source.section_heading;
                meta.append(sectionHeading);
            }
            if (source.chunk_index !== null && source.chunk_index !== undefined) {
                const chunk = document.createElement("span");
                chunk.className = "assistant-source-location";
                chunk.textContent = `Chunk ${Number(source.chunk_index) + 1}`;
                meta.append(chunk);
            }
            if (source.zone_relevance) {
                const zone = document.createElement("span");
                zone.className = `assistant-zone-label assistant-zone-badge ${source.zone_relevance}`;
                zone.textContent = source.zone_relevance.replaceAll("_", " ");
                meta.append(zone);
            }
            if (meta.childNodes.length) passage.append(meta);
            const text = document.createElement("p");
            text.className = "assistant-passage-text";
            text.textContent = source.text || "Passage text was not returned.";
            passage.append(text);
            group.append(passage);
        });
        section.append(group);
    });
    container.append(section);
}

async function initSafetyAssistantPage() {
    const form = document.getElementById("assistantForm");
    const status = document.getElementById("assistantStatus");
    const output = document.getElementById("assistantOutput");
    const imageInput = document.getElementById("assistantImage");
    const imagePreviewWrap = document.getElementById("assistantImagePreviewWrap");
    const imagePreview = document.getElementById("assistantImagePreview");
    let imagePreviewUrl = null;
    const setStatus = (message, state = "neutral") => {
        status.textContent = message;
        status.dataset.state = state;
    };
    const addBlock = (parent, heading, content, className = "assistant-answer-markdown") => {
        const section = document.createElement("section");
        section.className = "assistant-section";
        const title = document.createElement("h2");
        title.textContent = heading;
        section.append(title);
        const body = document.createElement("div");
        body.className = className;
        if (className === "assistant-answer-markdown") renderAssistantMarkdown(body, content);
        else if (content instanceof Node) body.append(content);
        else body.textContent = content;
        section.append(body);
        parent.append(section);
    };
    const splitAnswer = (markdown) => {
        const blocks = [];
        let current = null;
        const intro = [];
        String(markdown || "").replace(/\r\n?/g, "\n").split("\n").forEach((line) => {
            const match = line.match(/^\s*#{1,4}\s+(?:(\d+)[.)]\s*)?(.+?)\s*#*\s*$/);
            if (match) {
                current = { title: match[2].trim(), lines: [] };
                blocks.push(current);
            } else if (current) current.lines.push(line);
            else intro.push(line);
        });
        return { intro: intro.join("\n").trim(), blocks: blocks.map((block) => ({ ...block, content: block.lines.join("\n").trim() })) };
    };
    const titleMatches = (title, pattern) => pattern.test(title);

    const clearImagePreview = () => {
        if (imagePreviewUrl) URL.revokeObjectURL(imagePreviewUrl);
        imagePreviewUrl = null;
        imagePreview.removeAttribute("src");
        imagePreviewWrap.hidden = true;
    };
    imageInput.addEventListener("change", () => {
        clearImagePreview();
        const file = imageInput.files?.[0];
        if (!file) return;
        imagePreviewUrl = URL.createObjectURL(file);
        imagePreview.src = imagePreviewUrl;
        imagePreviewWrap.hidden = false;
    });
    document.getElementById("assistantImageClear").addEventListener("click", () => {
        imageInput.value = "";
        clearImagePreview();
    });
    document.getElementById("assistantClear").addEventListener("click", () => {
        form.reset();
        clearImagePreview();
        output.replaceChildren();
        output.hidden = true;
        setStatus("Ready", "ready");
    });
    try {
        const repositories = await requestJson("/api/repositories");
        const select = document.getElementById("assistantRepository");
        (repositories.repositories || []).forEach((repo) => select.add(new Option(`${repo.name} (${repo.document_count})`, repo.repository_id)));
    } catch (error) {
        setStatus(`Repository filters unavailable: ${error.message}`, "warning");
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("assistantSubmit");
        const topK = Number(document.getElementById("assistantTopK").value);
        if (!Number.isInteger(topK) || topK < 1 || topK > 10) {
            setStatus("Top passages must be an integer from 1 to 10.", "warning");
            return;
        }
        const data = new FormData();
        data.append("question", document.getElementById("assistantQuery").value.trim());
        data.append("top_k", String(topK));
        const repository = document.getElementById("assistantRepository").value;
        const category = document.getElementById("assistantCategory").value;
        const zone = document.getElementById("assistantZone").value.trim();
        if (repository) data.append("repository_id", repository);
        if (category) data.append("category", category);
        if (zone) data.append("zone", zone);
        const image = document.getElementById("assistantImage").files[0];
        if (image) data.append("image", image);
        button.disabled = true;
        output.hidden = true;
        output.replaceChildren();
        setStatus("Running query understanding, retrieval, and evidence checks…", "loading");

        try {
            const result = await requestJson("/api/safety-assistant", { method: "POST", body: data });
            output.replaceChildren();

            const generationFailed = result.generation_status === "failed";
            const answerParts = splitAnswer(result.answer || "");
            const direct = answerParts.blocks.find((block) => titleMatches(block.title, /^direct answer$/i));
            const directText = generationFailed
                ? (result.generation_error || "AI answer generation failed. Available visual analysis and retrieved passages are shown below.")
                : result.visual_analysis?.visual_summary?.direct_answer
                || result.visual_evidence?.visual_summary?.direct_answer
                || direct?.content || answerParts.intro || result.answer
                || "The available evidence does not provide enough information to answer.";

            // 1. Direct Answer
            addBlock(output, "Direct Answer", directText);

            const visual = result.visual_analysis || result.visual_evidence;
            const assessment = result.safety_assessment;

            // 2. Annotated Workplace Image
            if (result.annotated_image_url) {
                const imageSection = document.createElement("section");
                imageSection.className = "assistant-section";
                imageSection.append(makeElement("h2", "", "Annotated Workplace Image"));
                const body = document.createElement("div");
                body.className = "assistant-output-image";
                const annotated = document.createElement("img");
                annotated.alt = "YOLO annotated workplace image";
                const download = makeElement("button", "button button-muted", "Download annotated image");
                download.type = "button";
                download.disabled = true;
                download.addEventListener("click", () => downloadAuthenticatedMedia(annotated, `vigilantai-${result.analysis_id || "annotated"}.jpg`));
                body.append(annotated, download);
                imageSection.append(body);
                output.append(imageSection);
                loadAuthenticatedMedia(annotated, result.annotated_image_url).then((url) => { download.disabled = !url; }).catch(() => {
                    body.replaceChildren(makeElement("p", "assistant-empty-state", "The protected annotated image could not be loaded."));
                });
            }

            // 3. People Count Summary (if visual data present)
            if (visual || assessment) {
                const countSection = document.createElement("section");
                countSection.className = "assistant-section";
                countSection.append(makeElement("h2", "", "People Count Summary"));

                const counts = assessment?.person_counts || {};
                const unique = counts.unique_people ?? assessment?.unique_person_count ?? visual?.visual_summary?.unique_person_count ?? 0;
                const raw = counts.raw_detections ?? assessment?.raw_person_detection_count ?? visual?.detected_class_summary?.person ?? unique;
                const qualifying = counts.qualifying_detections ?? (Array.isArray(assessment?.person_assessments) ? assessment.person_assessments.length : unique);
                const lowConf = counts.low_confidence_detections ?? Math.max(0, raw - qualifying);
                const duplicates = counts.duplicate_detections ?? 0;

                const grid = document.createElement("div");
                grid.className = "assistant-count-grid";
                const addCountCard = (lbl, val) => {
                    const c = document.createElement("div");
                    c.className = "assistant-count-card";
                    const s = document.createElement("span");
                    s.textContent = lbl;
                    const st = document.createElement("strong");
                    st.textContent = String(val);
                    c.append(s, st);
                    grid.append(c);
                };
                addCountCard("Assessed Unique People", unique);
                addCountCard("Raw Person Detections", raw);
                addCountCard("Qualifying (≥ 0.40)", qualifying);
                addCountCard("Low-Confidence (< 0.40)", lowConf);
                addCountCard("Duplicates (IoU > 0.50)", duplicates);
                countSection.append(grid);

                const explanation = counts.underestimate_explanation
                    || assessment?.underestimate_explanation
                    || "The assessed count reflects qualifying, non-duplicate detections. Distant, heavily occluded, or low-confidence workers may be excluded, so it may be lower than the actual number of people in the scene.";
                const expP = document.createElement("p");
                expP.className = "assistant-source-location";
                expP.textContent = explanation;
                countSection.append(expP);

                output.append(countSection);
            }

            // 4. PPE Detection Summary — helmets, vests, gloves, boots, goggles and other supported classes
            if (visual || assessment) {
                const ppeSection = document.createElement("section");
                ppeSection.className = "assistant-section";
                ppeSection.append(makeElement("h2", "", "PPE Detection Summary"));

                const detections = Array.isArray(result.detections) ? result.detections : (visual?.detections || []);
                const categoryCounts = {};
                detections.forEach((d) => {
                    const name = String(d.class_name || "").toLowerCase();
                    categoryCounts[name] = (categoryCounts[name] || 0) + 1;
                });

                const supportedCategories = [
                    { label: "Helmet", key: "helmet" },
                    { label: "No helmet (explicit model class)", key: "no_helmet" },
                    { label: "High-Visibility Vest", key: "vest" },
                    { label: "Gloves", key: "gloves" },
                    { label: "No gloves (explicit model class)", key: "no_gloves" },
                    { label: "Boots", key: "boots" },
                    { label: "No boots (explicit model class)", key: "no_boots" },
                    { label: "Goggles", key: "goggles" },
                    { label: "No goggles (explicit model class)", key: "no_goggle" },
                    { label: "Person", key: "person" },
                    { label: "None", key: "none" },
                ];

                const ppeGrid = document.createElement("div");
                ppeGrid.className = "assistant-count-grid";
                supportedCategories.forEach((cat) => {
                    const count = categoryCounts[cat.key] || 0;
                    const c = document.createElement("div");
                    c.className = "assistant-count-card";
                    const s = document.createElement("span");
                    s.textContent = cat.label;
                    const st = document.createElement("strong");
                    st.textContent = `${count} detected`;
                    c.append(s, st);
                    ppeGrid.append(c);
                });
                ppeSection.append(ppeGrid);

                const unsupportedBox = document.createElement("div");
                unsupportedBox.className = "assistant-unsupported-box";
                unsupportedBox.innerHTML = `<strong>Unsupported PPE Categories Notice:</strong> Hearing protection / earplugs, respirators / dust masks, face shields, safety harnesses, and <code>no_vest</code> are not supported by the loaded YOLO model. Compliance for these items cannot be verified automatically and requires dedicated dataset annotation and model retraining.`;
                ppeSection.append(unsupportedBox);

                if (detections.length) {
                    const detListTitle = document.createElement("h3");
                    detListTitle.textContent = `All Individual Detections (${detections.length})`;
                    ppeSection.append(detListTitle);
                    const detectionList = document.createElement("ul");
                    detectionList.className = "assistant-result-list";
                    detections.forEach((detection) => {
                        const line = document.createElement("li");
                        const confidence = Number(detection.confidence);
                        const confStr = Number.isFinite(confidence) ? `${(confidence * 100).toFixed(1)}%` : "unavailable";
                        const bbox = Array.isArray(detection.bbox_xyxy) ? ` [${detection.bbox_xyxy.map((v) => Number(v).toFixed(1)).join(", ")}]` : "";
                        line.textContent = `${detection.class_name || "Unknown class"} · Confidence ${confStr}${bbox}`;
                        detectionList.append(line);
                    });
                    ppeSection.append(detectionList);
                } else {
                    ppeSection.append(makeElement("p", "assistant-empty-state", "No supported PPE classes were detected in the image. This does not prove PPE is missing."));
                }
                output.append(ppeSection);
            }

            // 5. Person-Wise PPE Assessment
            if (assessment) {
                const assessSection = document.createElement("section");
                assessSection.className = "assistant-section";
                assessSection.append(makeElement("h2", "", "Person-Wise PPE Assessment"));

                const configured = Array.isArray(assessment.configured_required_items)
                    ? assessment.configured_required_items.join(", ")
                    : Array.isArray(assessment.required_items) ? assessment.required_items.join(", ") : "helmet, vest";
                const scopeNotice = document.createElement("p");
                scopeNotice.className = "assistant-source-location";
                scopeNotice.textContent = `Configured PPE Assessment Score evaluates configured items (${configured}) against automated thresholds. This is not an overall workplace compliance score.`;
                assessSection.append(scopeNotice);

                const people = Array.isArray(assessment.person_assessments) ? assessment.person_assessments : [];
                if (!people.length) {
                    assessSection.append(makeElement("p", "assistant-empty-state", assessment.message || "No person assessments are available."));
                } else {
                    const list = document.createElement("div");
                    people.forEach((person) => {
                        const card = document.createElement("article");
                        card.className = "assistant-person-card";
                        const heading = document.createElement("h3");
                        const score = Number.isFinite(person.safety_score)
                            ? ` · ${person.safety_score.toFixed(1)}% Configured PPE Score`
                            : " · Score unavailable";
                        heading.textContent = `${person.person_id || "Worker"}${score}`;
                        card.append(heading);

                        const personMeta = document.createElement("p");
                        personMeta.className = "assistant-source-location";
                        const personConf = Number.isFinite(Number(person.person_confidence)) ? `${(Number(person.person_confidence) * 100).toFixed(1)}%` : "unavailable";
                        const bboxStr = Array.isArray(person.person_bbox_xyxy) ? `[${person.person_bbox_xyxy.map((v) => Number(v).toFixed(1)).join(", ")}]` : "unavailable";
                        personMeta.textContent = `Detection confidence: ${personConf} · Bounding box: ${bboxStr}`;
                        card.append(personMeta);

                        const items = Array.isArray(person.assessed_items) ? person.assessed_items : [];
                        if (items.length) {
                            const table = document.createElement("div");
                            items.forEach((item) => {
                                const row = document.createElement("div");
                                row.className = "assistant-item-row";
                                const itemLabel = document.createElement("strong");
                                itemLabel.textContent = (item.item || "item").toUpperCase();
                                const pill = document.createElement("span");
                                const rawStatus = String(item.status || "unknown");
                                pill.className = `assistant-status-pill ${rawStatus}`;
                                pill.textContent = rawStatus === "present" ? "SAFE"
                                    : ["missing", "explicitly_missing"].includes(rawStatus) ? "VIOLATION"
                                    : "INCONCLUSIVE";
                                const reason = document.createElement("span");
                                reason.className = "assistant-source-location";
                                reason.textContent = item.reason || (rawStatus === "present" || ["missing", "explicitly_missing"].includes(rawStatus)
                                    ? ""
                                    : "INCONCLUSIVE — evidence is insufficient.");
                                row.append(itemLabel, pill, reason);
                                table.append(row);
                            });
                            card.append(table);
                        }
                        list.append(card);
                    });
                    assessSection.append(list);
                }

                const violations = Array.isArray(assessment.violation_details) ? assessment.violation_details : [];
                const violHeading = document.createElement("h3");
                violHeading.textContent = `Explicit Model-Indicated PPE Exceptions (${violations.length})`;
                assessSection.append(violHeading);
                if (violations.length) {
                    const ul = document.createElement("ul");
                    ul.className = "assistant-result-list";
                    violations.forEach((v) => {
                        const li = document.createElement("li");
                        const conf = Number(v.confidence);
                        const confStr = Number.isFinite(conf) ? `${(conf * 100).toFixed(1)}%` : "unavailable";
                        li.textContent = `${v.person_id || "Worker"}: ${v.class_name || v.item} (${confStr} confidence)`;
                        ul.append(li);
                    });
                    assessSection.append(ul);
                } else {
                    const noViol = document.createElement("p");
                    noViol.className = "assistant-source-location";
                    noViol.textContent = "No confirmed missing-PPE detections are saved for this analysis.";
                    assessSection.append(noViol);
                }

                output.append(assessSection);
            }

            // 6. Policy Analysis
            const policyBlocks = answerParts.blocks.filter((b) => titleMatches(b.title, /relevant workplace policy|policy analysis|policy requirements|relevant policy|policy evidence/i));
            const hasDocumentBranch = result.query_intent !== "image_analysis";
            if (hasDocumentBranch || policyBlocks.length || (result.retrieved_sources && result.retrieved_sources.length)) {
                const policySection = document.createElement("section");
                policySection.className = "assistant-section";
                policySection.append(makeElement("h2", "", "Policy Analysis"));

                if (policyBlocks.length) {
                    policyBlocks.forEach((block) => {
                        const article = document.createElement("div");
                        article.className = "assistant-answer-markdown";
                        if (block.title.toLowerCase() !== "policy analysis") {
                            article.append(makeElement("h3", "", block.title));
                        }
                        const rendered = document.createElement("div");
                        renderAssistantMarkdown(rendered, block.content);
                        article.append(rendered);
                        policySection.append(article);
                    });
                } else if ((result.retrieved_sources || result.sources || []).length) {
                    const p = document.createElement("p");
                    p.textContent = "Retrieved policy provisions governing the requested safety query are cited in the document passages below.";
                    policySection.append(p);
                } else {
                    policySection.append(makeElement("p", "assistant-empty-state", "No policy analysis was generated because no relevant safety policy documents were matched."));
                }
                output.append(policySection);
            }

            // 7. Policy Applicability
            const zoneInfo = result.zone_relevance;
            const applicabilityBlock = answerParts.blocks.find((b) => titleMatches(b.title, /policy applicability/i));
            if (hasDocumentBranch || zoneInfo || applicabilityBlock) {
                const zoneSection = document.createElement("section");
                zoneSection.className = "assistant-section";
                zoneSection.append(makeElement("h2", "", "Policy Applicability"));

                const classification = zoneInfo?.classification || (zoneInfo?.matched ? "zone_match" : "zone_not_specified");
                const badge = document.createElement("span");
                badge.className = `assistant-zone-badge ${classification}`;
                badge.textContent = classification.replaceAll("_", " ").toUpperCase();
                zoneSection.append(badge);

                const summaryText = zoneInfo?.summary || applicabilityBlock?.content || "Policy applicability is assessed based strictly on user-supplied parameters.";
                const p = document.createElement("p");
                p.className = "assistant-source-location";
                p.textContent = summaryText;
                zoneSection.append(p);

                const reminder = document.createElement("p");
                reminder.className = "assistant-source-location";
                reminder.style.fontSize = "11px";
                reminder.textContent = "Note: Policy applicability is evaluated solely against user-supplied zone parameters. Zones are never inferred or guessed from workplace images.";
                zoneSection.append(reminder);

                output.append(zoneSection);
            }

            // 8. Corrective Actions
            const actions = answerParts.blocks.find((b) => titleMatches(b.title, /corrective actions|recommended actions|recommendations/i));
            if (!generationFailed && (actions?.content || hasDocumentBranch || assessment)) {
                const actionSection = document.createElement("section");
                actionSection.className = "assistant-section";
                actionSection.append(makeElement("h2", "", "Corrective Actions"));
                if (actions?.content) {
                    const body = document.createElement("div");
                    body.className = "assistant-answer-markdown";
                    renderAssistantMarkdown(body, actions.content);
                    actionSection.append(body);
                } else {
                    const p = document.createElement("p");
                    p.textContent = "Review PPE status and policy guidelines. Workers with unverified or missing PPE should be issued compliant gear before entering operational zones.";
                    actionSection.append(p);
                }
                const disclaimer = document.createElement("p");
                disclaimer.className = "assistant-source-location";
                disclaimer.style.marginTop = "8px";
                disclaimer.textContent = "Recommendations may require verification by a qualified site safety professional.";
                actionSection.append(disclaimer);
                output.append(actionSection);
            }

            // 9. Retrieved Document Passages and citations
            if (hasDocumentBranch || (result.retrieved_sources && result.retrieved_sources.length)) {
                renderAssistantSources(output, result.retrieved_sources || result.sources || []);
            }

            // 10. Actual LangGraph execution steps
            const steps = result.workflow_steps || result.execution || [];
            if (steps.length) {
                const stepSection = document.createElement("section");
                stepSection.className = "assistant-section";
                stepSection.append(makeElement("h2", "", "LangGraph Execution Steps"));
                const p = document.createElement("p");
                p.className = "assistant-execution";
                p.textContent = `Actual executed steps: ${steps.join(" → ")}`;
                stepSection.append(p);
                output.append(stepSection);
            }

            if (generationFailed) {
                setStatus("Answer generation failed. Available visual results and retrieved passages are preserved below.", "error");
            } else if (result.validation?.grounding_status === "grounded" || result.validation?.grounding_status === "visual_only") {
                setStatus("Workflow completed.", "success");
            } else if (result.validation?.grounding_status === "retrieved_but_no_cited_claims") {
                setStatus("Evidence retrieved, but no answer claims could be verified. Review the passages below.", "warning");
            } else {
                setStatus("Workflow completed with cautionary validation.", "warning");
            }

            output.hidden = false;
        } catch (error) {
            setStatus(error.message || "The safety assistant request failed.", "error");
        } finally {
            button.disabled = false;
        }
    });
}

async function initViolationMonitoringPage() {
    const tableBody = document.getElementById("violationsTableBody");
    if (!tableBody) return;

    let currentPage = 1;
    let pageSize = 20;
    let totalRecords = 0;
    let totalPages = 1;
    let activeViolation = null;
    const chartInstances = new Map();

    const searchInput = document.getElementById("violationSearchInput");
    const statusFilter = document.getElementById("violationFilterStatus");
    const categoryFilter = document.getElementById("violationFilterCategory");
    const locationFilter = document.getElementById("violationFilterLocation");
    const departmentFilter = document.getElementById("violationFilterDepartment");
    const severityFilter = document.getElementById("violationFilterSeverity");
    const fromFilter = document.getElementById("violationFilterFrom");
    const toFilter = document.getElementById("violationFilterTo");
    const sortBy = document.getElementById("violationSortBy");
    const sortOrder = document.getElementById("violationSortOrder");
    const applyBtn = document.getElementById("applyViolationsFilterBtn");
    const resetBtn = document.getElementById("resetViolationsFilterBtn");
    const refreshBtn = document.getElementById("refreshViolationsBtn");
    const filterSummary = document.getElementById("violationFilterSummary");
    const noticeElm = document.getElementById("violationsNotice");
    const emptyState = document.getElementById("violationsEmptyState");
    const emptyMsg = document.getElementById("violationsEmptyMessage");
    const clearEmptyBtn = document.getElementById("clearSearchEmptyBtn");

    const pageSizeSelect = document.getElementById("violationsPageSize");
    const prevBtn = document.getElementById("violationsPrevBtn");
    const nextBtn = document.getElementById("violationsNextBtn");
    const pageNumElm = document.getElementById("violationsPageNumber");
    const pageInfoElm = document.getElementById("violationsPageInfo");
    const tablePanel = document.getElementById("violationsTablePanel");
    const kpiFilterButtons = [...document.querySelectorAll("[data-violation-status]")];

    const categoryNames = {
        helmet: "Missing Helmet",
        vest: "Missing Safety Vest",
        boots: "Missing Boots",
        gloves: "Missing Gloves",
        goggles: "Missing Goggles",
    };

    function escapeHtml(value) {
        if (value === null || value === undefined) return "";
        return String(value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function formatItemName(item) {
        const norm = String(item || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
        return categoryNames[norm] || `Missing ${norm.charAt(0).toUpperCase() + norm.slice(1)}`;
    }

    function buildFilterQuery() {
        const params = new URLSearchParams();
        if (statusFilter?.value && statusFilter.value !== "all") params.set("status", statusFilter.value);
        if (categoryFilter?.value && categoryFilter.value !== "all") params.set("item", categoryFilter.value);
        if (locationFilter?.value && locationFilter.value !== "all") params.set("location", locationFilter.value);
        if (departmentFilter?.value && departmentFilter.value !== "all") params.set("department", departmentFilter.value);
        if (severityFilter?.value && severityFilter.value !== "all") params.set("severity", severityFilter.value);
        if (fromFilter?.value) params.set("start_date", fromFilter.value);
        if (toFilter?.value) params.set("end_date", toFilter.value);
        if (searchInput?.value?.trim()) params.set("search", searchInput.value.trim());
        if (sortBy?.value) params.set("sort_by", sortBy.value);
        if (sortOrder?.value) params.set("sort_order", sortOrder.value);
        return params;
    }

    function syncKpiFilterState() {
        const activeStatus = statusFilter?.value || "all";
        kpiFilterButtons.forEach((button) => {
            const selected = button.dataset.violationStatus === activeStatus;
            button.classList.toggle("is-active", selected);
            button.setAttribute("aria-pressed", String(selected));
        });
    }

    function clearFiltersExceptStatus() {
        if (searchInput) searchInput.value = "";
        if (categoryFilter) categoryFilter.value = "all";
        if (locationFilter) locationFilter.value = "all";
        if (departmentFilter) departmentFilter.value = "all";
        if (severityFilter) severityFilter.value = "all";
        if (fromFilter) fromFilter.value = "";
        if (toFilter) toFilter.value = "";
        if (sortBy) sortBy.value = "created_at";
        if (sortOrder) sortOrder.value = "desc";
    }

    async function applyKpiStatus(status) {
        clearFiltersExceptStatus();
        if (statusFilter) statusFilter.value = status;
        currentPage = 1;
        syncKpiFilterState();
        await Promise.all([loadTable(), loadMetrics()]);
        tablePanel?.scrollIntoView({ behavior: "smooth", block: "start" });
        tablePanel?.focus({ preventScroll: true });
    }

    async function loadMetrics() {
        try {
            const query = buildFilterQuery();
            const filterParams = new URLSearchParams(query);
            filterParams.delete("sort_by");
            filterParams.delete("sort_order");
            const summaryRequest = requestJson("/api/violations/metrics");
            const filteredRequest = filterParams.size
                ? requestJson(`/api/violations/metrics?${filterParams.toString()}`)
                : summaryRequest;
            const [summaryMetrics, chartMetrics] = await Promise.all([summaryRequest, filteredRequest]);
            if (!summaryMetrics || !chartMetrics) return;
            syncKpiFilterState();

            document.getElementById("metricTotalViolations").textContent = (summaryMetrics.total_violations ?? 0).toLocaleString();
            document.getElementById("metricPendingViolations").textContent = (summaryMetrics.pending_violations ?? 0).toLocaleString();
            document.getElementById("metricReviewedViolations").textContent = (summaryMetrics.reviewed_violations ?? 0).toLocaleString();
            document.getElementById("metricResolvedViolations").textContent = (summaryMetrics.resolved_violations ?? 0).toLocaleString();

            const rate = Number(summaryMetrics.resolution_rate ?? 0);
            document.getElementById("metricResolutionRate").textContent = `${rate}%`;
            const bar = document.getElementById("metricResolutionBar");
            if (bar) {
                bar.style.width = `${Math.max(0, Math.min(100, rate))}%`;
                bar.parentElement?.setAttribute("aria-valuenow", String(rate));
            }

            // Populate Locations dropdown dynamically if empty
            if (locationFilter && locationFilter.options.length <= 1 && summaryMetrics.available_locations?.length) {
                const currentVal = locationFilter.value;
                summaryMetrics.available_locations.forEach((loc) => {
                    const opt = document.createElement("option");
                    opt.value = loc;
                    opt.textContent = loc;
                    locationFilter.appendChild(opt);
                });
                locationFilter.value = currentVal;
            }

            // Populate Departments dropdown dynamically if empty
            if (departmentFilter && departmentFilter.options.length <= 1 && summaryMetrics.available_departments?.length) {
                const currentVal = departmentFilter.value;
                summaryMetrics.available_departments.forEach((dept) => {
                    const opt = document.createElement("option");
                    opt.value = dept;
                    opt.textContent = dept;
                    departmentFilter.appendChild(opt);
                });
                departmentFilter.value = currentVal;
            }

            // Render Charts
            renderCharts(chartMetrics);
        } catch (error) {
            console.error("Failed to load violation metrics:", error);
        }
    }

    function renderCharts(metrics) {
        if (!window.Chart) return;

        // Chart 1: Categories
        const catCanvas = document.getElementById("categoryChart");
        const catEmpty = document.getElementById("categoryEmpty");
        chartInstances.get("category")?.destroy();
        if (catCanvas && catEmpty) {
            const items = metrics.by_category || [];
            if (!items.length) {
                catCanvas.hidden = true;
                catEmpty.hidden = false;
            } else {
                catEmpty.hidden = true;
                catCanvas.hidden = false;
                const chart = new Chart(catCanvas, {
                    type: "bar",
                    data: {
                        labels: items.map((i) => i.category || formatItemName(i.item)),
                        datasets: [{
                            label: "Violations",
                            data: items.map((i) => i.count),
                            backgroundColor: ["#245ea8", "#087f8c", "#20856a", "#6d5bd0", "#37a0bc"],
                            borderRadius: 7,
                            borderSkipped: false,
                        }],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        indexAxis: "y",
                        plugins: {
                            legend: { display: false },
                            tooltip: {
                                backgroundColor: "#102b4e",
                                titleColor: "#ffffff",
                                bodyColor: "#eaf3ff",
                                padding: 12,
                                cornerRadius: 9,
                                displayColors: true,
                                callbacks: { label: (context) => ` ${context.parsed.x ?? context.parsed.y} saved violation${(context.parsed.x ?? context.parsed.y) === 1 ? "" : "s"}` },
                            },
                        },
                        scales: {
                            x: {
                                beginAtZero: true,
                                ticks: { precision: 0, color: "#526b88", font: { size: 12, weight: "600" } },
                                grid: { color: "rgba(82, 107, 136, .12)", drawBorder: false },
                            },
                            y: {
                                ticks: { color: "#24466f", font: { size: 12, weight: "600" } },
                                grid: { display: false, drawBorder: false },
                            },
                        },
                    },
                });
                chartInstances.set("category", chart);
            }
        }

        // Chart 2: Locations
        const locCanvas = document.getElementById("locationChart");
        const locEmpty = document.getElementById("locationEmpty");
        chartInstances.get("location")?.destroy();
        if (locCanvas && locEmpty) {
            const locs = metrics.by_location || [];
            if (!locs.length) {
                locCanvas.hidden = true;
                locEmpty.hidden = false;
            } else {
                locEmpty.hidden = true;
                locCanvas.hidden = false;
                const chart = new Chart(locCanvas, {
                    type: "bar",
                    data: {
                        labels: locs.map((l) => l.location),
                        datasets: [{
                            label: "Violations",
                            data: locs.map((l) => l.count),
                            backgroundColor: "rgba(36, 94, 168, .86)",
                            hoverBackgroundColor: "#087f8c",
                            borderRadius: 7,
                            borderSkipped: false,
                        }],
                    },
                    options: {
                        indexAxis: "y",
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { display: false },
                            tooltip: {
                                backgroundColor: "#102b4e", titleColor: "#fff", bodyColor: "#eaf3ff",
                                padding: 12, cornerRadius: 9,
                            },
                        },
                        scales: {
                            x: { beginAtZero: true, ticks: { precision: 0, color: "#526b88" }, grid: { color: "rgba(82, 107, 136, .12)", drawBorder: false } },
                            y: { ticks: { color: "#24466f", font: { size: 12, weight: "600" } }, grid: { display: false, drawBorder: false } },
                        },
                    },
                });
                chartInstances.set("location", chart);
            }
        }

        // Chart 3: Trend
        const trendCanvas = document.getElementById("trendChart");
        const trendEmpty = document.getElementById("trendEmpty");
        chartInstances.get("trend")?.destroy();
        if (trendCanvas && trendEmpty) {
            const trendData = metrics.trend || [];
            if (!trendData.length) {
                trendCanvas.hidden = true;
                trendEmpty.hidden = false;
            } else {
                trendEmpty.hidden = true;
                trendCanvas.hidden = false;
                const chart = new Chart(trendCanvas, {
                    type: "line",
                    data: {
                        labels: trendData.map((d) => d.date),
                        datasets: [
                            {
                                label: "Detected Violations",
                                data: trendData.map((d) => d.detected),
                                borderColor: "#245ea8",
                                backgroundColor: "rgba(36, 94, 168, 0.12)",
                                tension: 0.3,
                                fill: true,
                                pointRadius: 3,
                                pointHoverRadius: 6,
                                borderWidth: 3,
                            },
                            {
                                label: "Resolved",
                                data: trendData.map((d) => d.resolved),
                                borderColor: "#0e8c7b",
                                backgroundColor: "rgba(14, 140, 123, 0.11)",
                                tension: 0.3,
                                fill: true,
                                pointRadius: 3,
                                pointHoverRadius: 6,
                                borderWidth: 3,
                            },
                        ],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { position: "top", labels: { usePointStyle: true, pointStyle: "circle", color: "#24466f", padding: 18, font: { size: 12, weight: "600" } } },
                            tooltip: { backgroundColor: "#102b4e", titleColor: "#fff", bodyColor: "#eaf3ff", padding: 12, cornerRadius: 9, usePointStyle: true },
                        },
                        scales: {
                            x: { ticks: { color: "#526b88", font: { size: 11 } }, grid: { display: false } },
                            y: { beginAtZero: true, ticks: { precision: 0, color: "#526b88" }, grid: { color: "rgba(82, 107, 136, .12)", drawBorder: false } },
                        },
                    },
                });
                chartInstances.set("trend", chart);
            }
        }

        // Chart 4: Resolution Status Donut
        const statusCanvas = document.getElementById("statusChart");
        const statusEmpty = document.getElementById("statusEmpty");
        chartInstances.get("status")?.destroy();
        if (statusCanvas && statusEmpty) {
            const pending = metrics.pending_violations || 0;
            const reviewed = metrics.reviewed_violations || 0;
            const resolved = metrics.resolved_violations || 0;
            if (!pending && !reviewed && !resolved) {
                statusCanvas.hidden = true;
                statusEmpty.hidden = false;
            } else {
                statusEmpty.hidden = true;
                statusCanvas.hidden = false;
                const chart = new Chart(statusCanvas, {
                    type: "doughnut",
                    data: {
                        labels: ["Pending", "In Review", "Resolved"],
                        datasets: [{
                            data: [pending, reviewed, resolved],
                            backgroundColor: ["#087f8c", "#6d5bd0", "#20856a"],
                            hoverOffset: 8,
                            borderWidth: 3,
                            borderColor: "#f8fbff",
                        }],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { position: "bottom", labels: { usePointStyle: true, pointStyle: "circle", color: "#24466f", padding: 18, font: { size: 12, weight: "600" } } },
                            tooltip: { backgroundColor: "#102b4e", titleColor: "#fff", bodyColor: "#eaf3ff", padding: 12, cornerRadius: 9 },
                        },
                        cutout: "68%",
                    },
                });
                chartInstances.set("status", chart);
            }
        }
    }

    async function loadTable() {
        setNotice(noticeElm, "", false);
        tableBody.innerHTML = `<tr><td colspan="10" class="table-loading-cell">Loading violation records...</td></tr>`;

        try {
            const query = buildFilterQuery();
            query.set("page", String(currentPage));
            query.set("limit", String(pageSize));

            const res = await requestJson(`/api/violations?${query.toString()}`);
            const items = res?.items || [];
            totalRecords = res?.total || 0;
            totalPages = Math.max(1, Math.ceil(totalRecords / pageSize));
            if (currentPage > totalPages) {
                currentPage = totalPages;
                return loadTable();
            }

            updatePaginationInfo();

            if (!items.length) {
                tableBody.innerHTML = "";
                emptyState.hidden = false;
                emptyMsg.textContent = "No PPE violation records match the active search and filter criteria.";
                return;
            }

            emptyState.hidden = true;
            tableBody.innerHTML = "";

            const annotatedMediaLoads = [];

            items.forEach((item) => {
                const tr = document.createElement("tr");

                // 1. Detected Image
                const tdImg = document.createElement("td");
                const thumbWrap = makeElement("div", "thumb-preview-wrap");
                if (item.annotated_filename) {
                    const mediaUrl = `/api/results/${encodeURIComponent(item.analysis_id)}/annotated`;
                    let imgElm = null;
                    if (item.media_type === "video") {
                        thumbWrap.appendChild(makeElement("span", "thumb-video-label", "▶ Video"));
                        thumbWrap.title = "Play annotated detection video";
                    } else {
                        imgElm = makeElement("img", "annotated-thumb");
                        imgElm.alt = `Detection for ${item.violation_id}`;
                        imgElm.loading = "lazy";
                        thumbWrap.appendChild(imgElm);
                        thumbWrap.title = "Click to enlarge detection image";
                    }
                    thumbWrap.setAttribute("role", "button");
                    thumbWrap.tabIndex = 0;
                    thumbWrap.setAttribute("aria-label", item.media_type === "video" ? `Play annotated video for ${item.violation_id}` : `View annotated image for ${item.violation_id}`);
                    thumbWrap.addEventListener("click", () => openMediaModal(item, mediaUrl));
                    thumbWrap.addEventListener("keydown", (event) => {
                        if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            openMediaModal(item, mediaUrl);
                        }
                    });
                    if (imgElm) annotatedMediaLoads.push({ element: imgElm, url: mediaUrl });
                } else {
                    thumbWrap.innerHTML = `<span class="thumb-no-media">No Media</span>`;
                }
                tdImg.appendChild(thumbWrap);
                tr.appendChild(tdImg);

                // 2. Detection Date & Ref
                const tdDate = document.createElement("td");
                const dateText = formatDate(item.created_at);
                const shortId = (item.violation_id || "").slice(0, 8);
                tdDate.innerHTML = `<div><strong>${escapeHtml(dateText)}</strong></div><span class="violation-id-pill" title="${escapeHtml(item.violation_id)}">#${escapeHtml(shortId)}</span>`;
                tr.appendChild(tdDate);

                // 3. PPE Violation Type
                const tdType = document.createElement("td");
                const typeName = formatItemName(item.item);
                tdType.innerHTML = `<span class="violation-type-badge">${escapeHtml(typeName)}</span>`;
                tr.appendChild(tdType);

                // 4. Location
                const tdLoc = document.createElement("td");
                tdLoc.textContent = item.location || "Not provided";
                tr.appendChild(tdLoc);

                // 5. Department
                const tdDept = document.createElement("td");
                tdDept.textContent = item.department || "Not provided";
                tr.appendChild(tdDept);

                // 6. Worker Ref
                const tdWorker = document.createElement("td");
                tdWorker.innerHTML = `<code>${escapeHtml(item.person_id || "worker")}</code>`;
                tr.appendChild(tdWorker);

                // 7. Severity
                const tdSev = document.createElement("td");
                const sev = item.severity || "Medium";
                const sevClass = `severity-${sev.toLowerCase()}`;
                tdSev.innerHTML = `<span class="severity-badge ${sevClass}">${escapeHtml(sev)}</span>`;
                tr.appendChild(tdSev);

                // 8. Status
                const tdStatus = document.createElement("td");
                const st = (item.status || "pending").toLowerCase();
                tdStatus.innerHTML = `<span class="status-badge status-${st}">${escapeHtml(st)}</span>`;
                tr.appendChild(tdStatus);

                // 9. Corrective Action & Remarks
                const tdNotes = document.createElement("td");
                const parts = [];
                if (item.corrective_action) {
                    parts.push(`<div><strong>Action:</strong> ${escapeHtml(item.corrective_action)}</div>`);
                }
                if (item.remarks) {
                    parts.push(`<div class="muted-copy">${escapeHtml(item.remarks)}</div>`);
                }
                if (!parts.length) {
                    parts.push(`<span class="muted-copy" style="font-size:11px;">Pending review notes</span>`);
                }
                tdNotes.innerHTML = parts.join("");
                tr.appendChild(tdNotes);

                // 10. Actions
                const tdActions = document.createElement("td");
                tdActions.className = "action-buttons-cell";
                const reviewBtn = makeElement("button", "button button-primary button-small", "Review");
                reviewBtn.type = "button";
                reviewBtn.addEventListener("click", () => openReviewModal(item));

                const viewLink = makeElement("a", "button button-quiet button-small", "Details →");
                viewLink.href = `/analysis-detail?id=${encodeURIComponent(item.analysis_id)}`;
                viewLink.title = "View complete model analysis";

                tdActions.append(reviewBtn, viewLink);
                tr.appendChild(tdActions);

                tableBody.appendChild(tr);
            });

            // Load thumbnails with auth
            annotatedMediaLoads.forEach(({ element, url }) => {
                loadAuthenticatedMedia(element, url).catch(() => {});
            });

            if (filterSummary) {
                filterSummary.textContent = `Showing page ${currentPage} of ${totalPages} · ${totalRecords} matching records`;
            }
        } catch (error) {
            tableBody.innerHTML = `<tr><td colspan="10" class="table-loading-cell">Failed to load violations: ${escapeHtml(error.message)}</td></tr>`;
            setNotice(noticeElm, error.message || "Failed to query violations.", true);
        }
    }

    function updatePaginationInfo() {
        if (pageNumElm) pageNumElm.textContent = `Page ${currentPage} of ${totalPages}`;
        if (pageInfoElm) {
            const start = totalRecords === 0 ? 0 : (currentPage - 1) * pageSize + 1;
            const end = Math.min(totalRecords, currentPage * pageSize);
            pageInfoElm.textContent = `Showing ${start}–${end} of ${totalRecords}`;
        }
        if (prevBtn) prevBtn.disabled = currentPage <= 1;
        if (nextBtn) nextBtn.disabled = currentPage >= totalPages;
    }

    // Modal logic
    const reviewModal = document.getElementById("violationReviewModal");
    const reviewForm = document.getElementById("violationReviewForm");
    const closeReviewBtn = document.getElementById("closeReviewModalBtn");
    const cancelReviewBtn = document.getElementById("cancelReviewBtn");
    const quickActionSelect = document.getElementById("modalQuickActionSelect");
    const correctiveActionInput = document.getElementById("modalCorrectiveActionInput");
    const statusSelect = document.getElementById("modalStatusSelect");
    const remarksText = document.getElementById("modalRemarksText");
    const modalNotice = document.getElementById("modalNotice");
    const modalThumb = document.getElementById("modalMediaThumb");
    const modalNoThumb = document.getElementById("modalNoThumb");
    const viewFullMediaBtn = document.getElementById("viewFullMediaBtn");

    async function openReviewModal(item) {
        activeViolation = item;
        setNotice(modalNotice, "", false);

        document.getElementById("modalViolationId").textContent = item.violation_id;
        document.getElementById("modalViolationType").textContent = formatItemName(item.item);
        document.getElementById("modalPersonId").textContent = item.person_id || "worker";
        document.getElementById("modalCreatedAt").textContent = formatDate(item.created_at);
        document.getElementById("modalLocation").textContent = item.location || "Not provided";
        document.getElementById("modalDepartment").textContent = item.department || "Not provided";

        const sevElm = document.getElementById("modalSeverityBadge");
        if (sevElm) {
            sevElm.textContent = item.severity || "Medium";
            sevElm.className = `severity-badge severity-${(item.severity || "medium").toLowerCase()}`;
        }

        if (statusSelect) statusSelect.value = item.status || "pending";
        if (correctiveActionInput) correctiveActionInput.value = item.corrective_action || "";
        if (quickActionSelect) quickActionSelect.value = "";
        if (remarksText) remarksText.value = item.remarks || "";

        // Media thumbnail
        if (modalThumb && modalNoThumb) {
            if (item.annotated_filename) {
                modalThumb.hidden = false;
                modalNoThumb.hidden = true;
                const mediaUrl = `/api/results/${encodeURIComponent(item.analysis_id)}/annotated`;
                loadAuthenticatedMedia(modalThumb, mediaUrl).catch(() => {});
                if (viewFullMediaBtn) {
                    viewFullMediaBtn.hidden = false;
                    viewFullMediaBtn.onclick = () => openMediaModal(item, mediaUrl);
                }
            } else {
                modalThumb.hidden = true;
                modalNoThumb.hidden = false;
                if (viewFullMediaBtn) viewFullMediaBtn.hidden = true;
            }
        }

        // Fetch Audit Trail
        const timelineList = document.getElementById("modalAuditTimeline");
        if (timelineList) {
            timelineList.innerHTML = `<li class="timeline-loading">Loading audit trail...</li>`;
            try {
                const historyData = await requestJson(`/api/violations/${encodeURIComponent(item.violation_id)}/history`);
                const events = historyData?.items || [];
                if (!events.length) {
                    timelineList.innerHTML = `<li class="timeline-item"><div class="timeline-content">No historical updates recorded.</div></li>`;
                } else {
                    timelineList.innerHTML = "";
                    events.forEach((ev) => {
                        const li = document.createElement("li");
                        li.className = "timeline-item";
                        const prev = ev.previous_status ? `${ev.previous_status} → ` : "";
                        li.innerHTML = `
                            <div class="timeline-content">
                                <strong>Status: ${escapeHtml(prev)}${escapeHtml(ev.new_status)}</strong>
                                ${ev.remarks ? `<p style="margin:2px 0 0;">${escapeHtml(ev.remarks)}</p>` : ""}
                            </div>
                            <div class="timeline-meta">
                                ${escapeHtml(formatDate(ev.changed_at))} · User: ${escapeHtml(ev.changed_by || "system")}
                            </div>
                        `;
                        timelineList.appendChild(li);
                    });
                }
            } catch (err) {
                timelineList.innerHTML = `<li class="timeline-item"><div class="timeline-content" style="color:var(--red);">Failed to load history: ${escapeHtml(err.message)}</div></li>`;
            }
        }

        if (reviewModal && !reviewModal.open) {
            reviewModal.showModal();
        }
    }

    if (quickActionSelect && correctiveActionInput) {
        quickActionSelect.addEventListener("change", () => {
            if (quickActionSelect.value) {
                correctiveActionInput.value = quickActionSelect.value;
            }
        });
    }

    if (closeReviewBtn) closeReviewBtn.addEventListener("click", () => reviewModal?.close());
    if (cancelReviewBtn) cancelReviewBtn.addEventListener("click", () => reviewModal?.close());

    if (reviewForm) {
        reviewForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            if (!activeViolation) return;

            const saveBtn = document.getElementById("saveReviewBtn");
            if (saveBtn) saveBtn.disabled = true;
            setNotice(modalNotice, "", false);

            try {
                const newStatus = statusSelect?.value || "pending";
                const actionText = correctiveActionInput?.value?.trim() || null;
                const noteText = remarksText?.value?.trim() || null;

                const payload = {
                    status: newStatus,
                    corrective_action: actionText,
                    remarks: noteText,
                };

                await requestJson(`/api/violations/${encodeURIComponent(activeViolation.violation_id)}/status`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                });

                notifyViolationUpdated();

                reviewModal?.close();
                currentPage = 1;
                await Promise.all([loadTable(), loadMetrics()]);
            } catch (err) {
                setNotice(modalNotice, err.message || "Failed to update violation status.", true);
            } finally {
                if (saveBtn) saveBtn.disabled = false;
            }
        });
    }

    // Media Modal
    const mediaModal = document.getElementById("violationMediaModal");
    const closeMediaBtn = document.getElementById("closeMediaModalBtn");
    const largeImg = document.getElementById("largeMediaImage");
    const largeVid = document.getElementById("largeMediaVideo");
    const downloadLink = document.getElementById("downloadMediaLink");
    const largeCaption = document.getElementById("largeMediaCaption");

    function openMediaModal(item, url) {
        if (!mediaModal) return;
        const isVideo = item.media_type === "video";
        if (largeCaption) {
            largeCaption.textContent = `${formatItemName(item.item)} · ${item.location || ""} · ${formatDate(item.created_at)}`;
        }
        if (isVideo) {
            if (largeImg) largeImg.hidden = true;
            if (largeVid) {
                largeVid.hidden = false;
                loadAuthenticatedMedia(largeVid, url).then((objUrl) => {
                    if (downloadLink) downloadLink.href = objUrl || "#";
                });
            }
        } else {
            if (largeVid) largeVid.hidden = true;
            if (largeImg) {
                largeImg.hidden = false;
                loadAuthenticatedMedia(largeImg, url).then((objUrl) => {
                    if (downloadLink) downloadLink.href = objUrl || "#";
                });
            }
        }
        if (!mediaModal.open) mediaModal.showModal();
    }
    if (closeMediaBtn) closeMediaBtn.addEventListener("click", () => mediaModal?.close());

    // Export Modal
    const exportModal = document.getElementById("violationExportModal");
    const openExportBtn = document.getElementById("openExportModalBtn");
    const closeExportBtn = document.getElementById("closeExportModalBtn");
    const cancelExportBtn = document.getElementById("cancelExportBtn");
    const downloadExportBtn = document.getElementById("downloadExportBtn");
    const exportScopeText = document.getElementById("exportScopeText");
    const exportNotice = document.getElementById("exportNotice");
    const exportProgress = document.getElementById("exportProgress");

    if (openExportBtn && exportModal) {
        openExportBtn.addEventListener("click", () => {
            setNotice(exportNotice, "", false);
            if (exportProgress) exportProgress.hidden = true;
            if (exportScopeText) {
                const query = buildFilterQuery();
                const terms = [];
                if (query.get("status")) terms.push(`Status: ${query.get("status")}`);
                if (query.get("item")) terms.push(`Type: ${formatItemName(query.get("item"))}`);
                if (query.get("location")) terms.push(`Location: ${query.get("location")}`);
                if (query.get("department")) terms.push(`Dept: ${query.get("department")}`);
                if (query.get("search")) terms.push(`Search: "${query.get("search")}"`);
                exportScopeText.textContent = terms.length
                    ? `Filters applied: ${terms.join(" · ")} (${totalRecords} records)`
                    : `All recorded violations (${totalRecords} records)`;
            }
            if (!exportModal.open) exportModal.showModal();
        });
    }

    if (closeExportBtn) closeExportBtn.addEventListener("click", () => exportModal?.close());
    if (cancelExportBtn) cancelExportBtn.addEventListener("click", () => exportModal?.close());

    if (downloadExportBtn) {
        downloadExportBtn.addEventListener("click", async () => {
            const formatInput = document.querySelector('input[name="exportFormat"]:checked');
            const format = formatInput ? formatInput.value : "pdf";
            const query = buildFilterQuery();

            if (exportProgress) exportProgress.hidden = false;
            setNotice(exportNotice, "", false);
            downloadExportBtn.disabled = true;

            try {
                const endpoint = `/api/violations/export/${format}?${query.toString()}`;
                const response = await VigilantAuth.authorizedFetch(endpoint);
                if (!response.ok) {
                    const err = await response.json().catch(() => ({ detail: "Export request failed." }));
                    throw new Error(err.detail || "Export failed.");
                }
                const blob = await response.blob();
                const url = URL.createObjectURL(blob);
                const disposition = response.headers.get("Content-Disposition") || "";
                let filename = `VigilantAI_Violations.${format === "excel" ? "xlsx" : format}`;
                const match = disposition.match(/filename="?([^"]+)"?/);
                if (match && match[1]) filename = match[1];

                const a = document.createElement("a");
                a.href = url;
                a.download = filename;
                document.body.appendChild(a);
                a.click();
                a.remove();
                URL.revokeObjectURL(url);

                exportModal?.close();
            } catch (err) {
                setNotice(exportNotice, err.message || "Export download failed.", true);
            } finally {
                if (exportProgress) exportProgress.hidden = true;
                downloadExportBtn.disabled = false;
            }
        });
    }

    // Toggle charts button
    const toggleChartsBtn = document.getElementById("toggleChartsBtn");
    const chartsGrid = document.getElementById("violationsChartsGrid");
    if (toggleChartsBtn && chartsGrid) {
        toggleChartsBtn.addEventListener("click", () => {
            const isHidden = chartsGrid.hidden;
            chartsGrid.hidden = !isHidden;
            toggleChartsBtn.textContent = isHidden ? "Hide Charts" : "Show Charts";
            toggleChartsBtn.setAttribute("aria-expanded", String(isHidden));
        });
    }

    // Filter controls
    kpiFilterButtons.forEach((button) => {
        button.addEventListener("click", () => {
            const selectedStatus = button.dataset.violationStatus || "all";
            applyKpiStatus(selectedStatus).catch((error) => {
                setNotice(noticeElm, error.message || "Could not apply the status filter.", true);
            });
        });
    });

    if (applyBtn) {
        applyBtn.addEventListener("click", () => {
            currentPage = 1;
            loadTable();
            loadMetrics();
        });
    }

    if (resetBtn) {
        resetBtn.addEventListener("click", () => {
            if (searchInput) searchInput.value = "";
            if (statusFilter) statusFilter.value = "all";
            if (categoryFilter) categoryFilter.value = "all";
            if (locationFilter) locationFilter.value = "all";
            if (departmentFilter) departmentFilter.value = "all";
            if (severityFilter) severityFilter.value = "all";
            if (fromFilter) fromFilter.value = "";
            if (toFilter) toFilter.value = "";
            if (sortBy) sortBy.value = "created_at";
            if (sortOrder) sortOrder.value = "desc";
            currentPage = 1;
            loadTable();
            loadMetrics();
        });
    }

    if (clearEmptyBtn) {
        clearEmptyBtn.addEventListener("click", () => resetBtn?.click());
    }

    if (refreshBtn) {
        refreshBtn.addEventListener("click", () => {
            loadTable();
            loadMetrics();
        });
    }

    if (searchInput) {
        let debounceTimer;
        searchInput.addEventListener("input", () => {
            clearTimeout(debounceTimer);
            debounceTimer = setTimeout(() => {
                currentPage = 1;
                loadTable();
                loadMetrics();
            }, 350);
        });
    }

    if (pageSizeSelect) {
        pageSizeSelect.addEventListener("change", () => {
            pageSize = parseInt(pageSizeSelect.value, 10) || 20;
            currentPage = 1;
            loadTable();
        });
    }

    if (prevBtn) {
        prevBtn.addEventListener("click", () => {
            if (currentPage > 1) {
                currentPage -= 1;
                loadTable();
            }
        });
    }

    if (nextBtn) {
        nextBtn.addEventListener("click", () => {
            if (currentPage < totalPages) {
                currentPage += 1;
                loadTable();
            }
        });
    }

    // Listen for live resolution updates from other tabs
    window.addEventListener("vigilantai-violation-resolution-updated", () => {
        loadTable();
        loadMetrics();
    });
    if ("BroadcastChannel" in window) {
        const bc = new BroadcastChannel("vigilantai-analytics");
        bc.addEventListener("message", (e) => {
            if (e.data?.type === "violation-resolution-updated" || e.data?.type === "analysis-saved") {
                loadTable();
                loadMetrics();
            }
        });
    }

    function notifyViolationUpdated() {
        try {
            if ("BroadcastChannel" in window) {
                const bc = new BroadcastChannel("vigilantai-analytics");
                bc.postMessage({ type: "violation-resolution-updated" });
                bc.close();
            }
            localStorage.setItem("vigilantai-violation-resolution-updated", String(Date.now()));
            window.dispatchEvent(new CustomEvent("vigilantai-violation-resolution-updated"));
        } catch {}
    }

    // Initial load
    await Promise.all([loadMetrics(), loadTable()]);
}

async function startApplication() {
    await VigilantAuth.init();
    await VigilantAuth.requireAuth();
    if (!VigilantAuth.getUserProfile()) return;

    initApplicationShell();
    setActiveNavigation();
    initDocumentSectionNavigation();
    refreshSystemStatus();
    if (pageName === "home") initHomePage();
    if (pageName === "upload") initUploadPage();
    if (pageName === "workflow") initWorkflowPage();
    if (pageName === "violations") initViolationMonitoringPage();
    if (pageName === "results" || pageName === "reports") initRowReportsPage();
    if (pageName === "analytics") initAnalyticsPage();
    if (pageName === "analysis-detail") initAnalysisDetailPage();
    if (pageName === "settings") initSettingsPage();
    if (pageName === "safety-assistant") initSafetyAssistantPage();
}

startApplication().catch((error) => {
    console.error("Application authentication failed:", error);
});

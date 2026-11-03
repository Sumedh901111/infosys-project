"use strict";

const pageName = document.body.dataset.page;
const MAX_FILE_SIZE = 50 * 1024 * 1024;
const IMAGE_EXTENSIONS = new Set(["jpg", "jpeg", "png", "webp"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "avi"]);
const APPLICATION_NAVIGATION = [
    { key: "dashboard", label: "Dashboard", href: "/", icon: "<rect x='3' y='3' width='7' height='7' rx='1'/><rect x='14' y='3' width='7' height='5' rx='1'/><rect x='14' y='11' width='7' height='10' rx='1'/><rect x='3' y='13' width='7' height='8' rx='1'/>" },
    { key: "ppe-monitoring", label: "PPE Monitoring", href: "/workflow", icon: "<path d='M12 3 20 6v5c0 5-3.4 8.3-8 10-4.6-1.7-8-5-8-10V6l8-3Z'/><path d='m9 12 2 2 4-4'/>" },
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
    let response;
    try {
        response = await VigilantAuth.authorizedFetch(url, options);
    } catch (error) {
        if (error.name === "AuthenticationError") throw error;
        throw new Error("The API could not be reached. Check that the FastAPI server is running.");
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
        const label = available ? "PPE model ready" : "PPE detection unavailable";
        if (statusPill) {
            statusPill.textContent = label;
            statusPill.dataset.state = available ? "available" : "unavailable";
        }
        if (railStatus) railStatus.textContent = available ? "Model ready" : "Model unavailable";

        const homeModelState = document.getElementById("homeModelState");
        if (homeModelState) homeModelState.textContent = available ? "Ready" : "Unavailable";

        const analysisAvailability = document.getElementById("analysisAvailability");
        const analysisExplanation = document.getElementById("analysisExplanation");
        if (analysisAvailability) {
            analysisAvailability.textContent = available ? "Model available" : "Detection unavailable";
        }
        if (analysisExplanation) {
            analysisExplanation.textContent = data.detection?.message || "No model status is available.";
        }

        const inferenceStatus = document.getElementById("inferenceStatus");
        const inferenceTag = document.getElementById("inferenceTag");
        if (inferenceStatus) inferenceStatus.textContent = data.detection?.message || "Model status unavailable.";
        if (inferenceTag) {
            inferenceTag.textContent = available ? "Ready" : "Unavailable";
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

function initHomePage() {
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
    loadDashboardMetrics();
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

async function loadDashboardMetrics() {
    const metricRequests = await Promise.allSettled([
        requestJson("/api/knowledge/stats"),
        requestJson("/api/documents?status=completed"),
        requestJson("/api/analytics"),
    ]);
    const [documentsStats, processedDocuments, analytics] = metricRequests.map((result) =>
        result.status === "fulfilled" ? result.value : null,
    );
    const values = {
        homeDocuments: documentsStats?.total_documents,
        homeProcessed: processedDocuments?.total,
        homeIndexed: documentsStats?.indexed_documents,
        homeChunks: documentsStats?.total_chunks,
        homeDetections: analytics?.total_detections,
        homeViolations: analytics?.safety_rules_configured
            ? analytics.model_indicated_violation_count
            : "Not configured",
    };
    Object.entries(values).forEach(([id, value]) => {
        const element = document.getElementById(id);
        if (element) element.textContent = value === null || value === undefined ? "Unavailable" : String(value);
    });
    const failedRequests = metricRequests.filter((result) => result.status === "rejected").length;
    const notice = document.getElementById("dashboardMetricsNotice");
    if (notice && failedRequests) {
        notice.hidden = false;
        notice.textContent = "Some workspace metrics could not be loaded from the API.";
    }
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
            const data = await requestJson(endpoint, { method: "POST", body: formData });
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
        const steps = document.createElement("ol");
        data.steps.forEach((step) => {
            const item = document.createElement("li");
            item.append(makeElement("span", "", step.name), makeElement("span", `status-tag ${step.status}`, step.status));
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
    const fromFilter = document.getElementById("filterFrom");
    const toFilter = document.getElementById("filterTo");
    const refreshButton = document.getElementById("refreshResults");

    async function load() {
        const query = new URLSearchParams({ limit: "200" });
        if (statusFilter.value) query.set("status", statusFilter.value);
        if (mediaFilter.value) query.set("media_type", mediaFilter.value);
        if (violationFilter.value) query.set("violations", violationFilter.value);
        if (fromFilter.value) query.set("date_from", fromFilter.value);
        if (toFilter.value) query.set("date_to", toFilter.value);
        try {
            const { items } = await requestJson(`/api/results?${query}`);
            const annotatedMedia = [];
            tableBody.replaceChildren(...items.map((record) => {
                const row = document.createElement("tr");
                row.append(
                    makeElement("td", "file-cell", record.original_filename),
                    makeElement("td", "", record.media_type),
                    makeElement("td", "", formatDate(record.created_at)),
                    makeElement("td", "", record.status),
                );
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
                // Only show PDF Report button for image analyses
                if (record.media_type !== "video") {
                    const reportBtn = makeElement("button", "button button-muted button-small", "PDF Report");
                    reportBtn.type = "button";
                    reportBtn.title = `Download PDF Report for ${record.original_filename}`;
                    reportBtn.addEventListener("click", () => {
                        downloadPdfReport(record.analysis_id, reportBtn, "resultsNotice");
                    });
                    reportCell.append(reportBtn);
                }
                row.append(reportCell);

                const linkCell = makeElement("td");
                const link = makeElement("a", "text-link", "View →");
                link.href = `/analysis-detail?id=${encodeURIComponent(record.analysis_id)}`;
                linkCell.append(link);
                row.append(linkCell);
                return row;
            }));
            revokeDetachedMediaUrls();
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
        } catch (error) {
            tableBody.replaceChildren();
            revokeDetachedMediaUrls();
            emptyState.hidden = false;
            emptyState.querySelector("h2").textContent = "Results could not be loaded";
            emptyState.querySelector("p").textContent = error.message;
        }
    }

    statusFilter.addEventListener("change", load);
    mediaFilter.addEventListener("change", load);
    violationFilter.addEventListener("change", load);
    fromFilter.addEventListener("change", load);
    toFilter.addEventListener("change", load);
    refreshButton.addEventListener("click", load);
    await load();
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
            if (record.media_type !== "video") {
                downloadReportBtn.addEventListener("click", () => {
                    downloadPdfReport(record.analysis_id, downloadReportBtn, "detailError");
                });
            } else {
                downloadReportBtn.hidden = true;
            }
        }

        const detections = Array.isArray(record.detections) ? record.detections : [];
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
                        : "Insufficient data";
                    article.append(
                        makeElement("h3", "", `${person.person_id || "Person"} · ${scoreText}`),
                        makeElement("p", "muted-copy", `Risk: ${person.risk_level || "insufficient data"} · Detection confidence: ${person.person_confidence ?? "unavailable"}`),
                        makeElement("p", "muted-copy", `Person box [x1, y1, x2, y2]: ${Array.isArray(person.person_bbox_xyxy) ? person.person_bbox_xyxy.join(", ") : "unavailable"}`),
                    );
                    if (person.score_basis) article.append(makeElement("p", "muted-copy", person.score_basis));

                    const itemList = document.createElement("ul");
                    (person.assessed_items || []).forEach((item) => {
                        const itemRow = document.createElement("li");
                        itemRow.append(makeElement("strong", "", `${item.item}: ${item.status}`));
                        itemRow.append(makeElement("span", "", item.reason || "No explanation was saved."));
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
                assessmentEmpty.textContent = assessment.message || "Insufficient data: no identifiable person was available for this assessment.";
                assessmentEmpty.hidden = false;
            }

            const violations = Array.isArray(assessment.violation_details)
                ? assessment.violation_details
                : [];
            if (violations.length) {
                violationPanel.hidden = false;
                violationPanel.append(makeElement("h3", "", "Explicit model-indicated PPE exceptions"));
                violations.forEach((violation) => {
                    violationPanel.append(makeElement(
                        "p",
                        "notice error",
                        `${violation.person_id}: ${violation.class_name} for ${violation.item} · ${Number.isFinite(violation.confidence) ? `${(violation.confidence * 100).toFixed(1)}%` : "confidence unavailable"} · box ${Array.isArray(violation.bbox_xyxy) ? violation.bbox_xyxy.join(", ") : "unavailable"}`,
                    ));
                });
            } else if (assessment.status === "completed") {
                violationPanel.hidden = false;
                violationPanel.append(makeElement(
                    "p",
                    "muted-copy",
                    "No explicit missing-PPE class detections met the configured evidence rule. This is not proof that all PPE was worn; undetected items are not treated as violations.",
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
    const libraryNotice = document.getElementById("chartLibraryNotice");
    if (!refreshButton || !applyButton) return;

    const chartInstances = new Map();
    const palette = ["#1f64a3", "#167c79", "#5c91bd", "#739c9b", "#8ba4ba", "#5c7e9f", "#9aaebe", "#47738e", "#78a99d", "#a2afbd"];
    const statusColors = {
        completed: "#238269",
        failed: "#b83e46",
        processing: "#a96812",
        pending: "#1f64a3",
        queued: "#77879a",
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
            plugins: {
                legend: {
                    display: isDonut,
                    position: "bottom",
                    labels: { color: "#c4d0ce", padding: 16, usePointStyle: true, boxWidth: 8 },
                },
                tooltip: {
                    callbacks: {
                        label: (item) => `${item.label || item.dataset.label}: ${item.parsed.y ?? item.parsed}`,
                    },
                },
            },
        };
        if (!isDonut) {
            options.scales = {
                x: {
                    ticks: { color: "#b4c1bf", maxRotation: 0, autoSkip: true },
                    grid: { color: "rgba(157, 179, 175, 0.12)" },
                },
                y: {
                    beginAtZero: true,
                    ticks: { color: "#b4c1bf", precision: 0 },
                    grid: { color: "rgba(157, 179, 175, 0.12)" },
                },
            };
        }
        const dataset = {
            label,
            data: values,
            backgroundColor: isDonut ? colors : colors[0],
            borderColor: isDonut ? "#ffffff" : colors[0],
            borderWidth: isDonut ? 2 : 1,
        };
        if (type === "line") {
            dataset.backgroundColor = "rgba(31, 100, 163, 0.12)";
            dataset.borderColor = "#1f64a3";
            dataset.borderWidth = 2;
            dataset.fill = true;
            dataset.tension = 0.24;
            dataset.pointRadius = 3;
            dataset.pointHoverRadius = 5;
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
            const data = await requestJson(`/api/analytics?${query}`);
            if (currentRequest !== requestVersion) return;
            refreshClassOptions(data.available_detection_classes || []);
            document.getElementById("metricAnalyses").textContent = data.completed_analyses;
            document.getElementById("metricImages").textContent = data.images_analyzed;
            document.getElementById("metricVideos").textContent = data.videos_analyzed;
            document.getElementById("metricDetections").textContent = data.total_detections;
            document.getElementById("metricFailed").textContent = data.failed_analyses;
            document.getElementById("analyticsFilterSummary").textContent =
                `${data.filtered_analysis_count} matching saved analyses · ${data.completed_analyses} completed · ${data.failed_analyses} failed`;
            libraryNotice.hidden = Boolean(window.Chart);

            const completedContext = `${data.completed_analyses} completed analyses`;
            renderChart(
                "class",
                data.class_distribution.map((item) => item.label),
                data.class_distribution.map((item) => item.count),
                "bar",
                chartContext(data, `${data.total_detections} detections across ${completedContext}`),
                "No matching saved PPE detections for these filters.",
                palette,
                "Detections",
            );
            renderChart(
                "activity",
                data.activity.map((item) => item.date),
                data.activity.map((item) => item.count),
                "line",
                chartContext(data, `${completedContext}; dates shown only where saved analyses exist`),
                "No completed analyses in this date range.",
                ["#1f64a3"],
                "Completed analyses",
            );
            renderChart(
                "media",
                data.media_distribution.map((item) => item.label),
                data.media_distribution.map((item) => item.count),
                "doughnut",
                chartContext(data, completedContext),
                "No completed image or video analyses for these filters.",
                ["#4bd8ba", "#f2b45f"],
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
                ["#167c79"],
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
            if (event.data?.type === "analysis-saved") load();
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
    if (pageName === "results" || pageName === "reports") initResultsPage();
    if (pageName === "analytics") initAnalyticsPage();
    if (pageName === "analysis-detail") initAnalysisDetailPage();
    if (pageName === "settings") initSettingsPage();
}

startApplication().catch((error) => {
    console.error("Application authentication failed:", error);
});

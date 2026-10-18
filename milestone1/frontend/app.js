"use strict";

const pageName = document.body.dataset.page;
const MAX_FILE_SIZE = 50 * 1024 * 1024;
const IMAGE_EXTENSIONS = new Set(["jpg", "jpeg", "png", "webp"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "avi"]);

let selectedFile = null;
let previewUrl = null;
let uploadInProgress = false;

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

function setActiveNavigation() {
    document.querySelectorAll("[data-route]").forEach((link) => {
        const active = link.dataset.route === pageName;
        link.classList.toggle("active", active);
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    });
}

async function requestJson(url, options = {}) {
    let response;
    try {
        response = await fetch(url, options);
    } catch {
        throw new Error("The API could not be reached. Check that the FastAPI server is running.");
    }

    const responseText = await response.text();
    let payload;
    try {
        payload = JSON.parse(responseText);
    } catch {
        throw new Error("The server returned an invalid response.");
    }

    if (!response.ok) {
        const detail = payload.detail;
        const error = new Error(
            typeof detail === "string"
                ? detail
                : detail?.message || payload.message || "The request could not be completed."
        );
        error.payload = typeof detail === "object" ? detail : payload;
        error.status = response.status;
        throw error;
    }

    return payload;
}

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
                let annotatedImage = null;
                if (data.annotated_url) {
                    annotatedImage = makeElement("img", "annotated-result-image");
                    annotatedImage.src = data.annotated_url;
                    annotatedImage.alt = "Image annotated with actual PPE model detections";
                }
                resultPanel.hidden = false;
                const resultContent = [
                    makeElement("h2", "", "PPE analysis completed"),
                    makeElement("p", "", summary),
                    detectionList,
                    makeElement("p", "", `Analysis ID: ${data.analysis_id}`),
                    workflowLink,
                ];
                if (annotatedImage) resultContent.push(annotatedImage);
                resultPanel.replaceChildren(...resultContent);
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
                row.append(detectionCell);

                const annotatedCell = makeElement("td", "annotated-cell");
                if (record.annotated_filename) {
                    const annotatedLink = makeElement("a", "", "Open annotated image");
                    annotatedLink.href = `/api/results/${encodeURIComponent(record.analysis_id)}/annotated`;
                    annotatedLink.target = "_blank";
                    annotatedLink.rel = "noopener";
                    const annotatedImage = makeElement("img", "annotated-thumb");
                    annotatedImage.src = annotatedLink.href;
                    annotatedImage.alt = `PPE detections annotated for ${record.original_filename}`;
                    annotatedImage.loading = "lazy";
                    annotatedLink.replaceChildren(annotatedImage);
                    annotatedCell.append(annotatedLink);
                } else {
                    annotatedCell.textContent = "Not generated";
                }
                row.append(annotatedCell);

                const linkCell = makeElement("td");
                const link = makeElement("a", "text-link", "View →");
                link.href = `/workflow?analysis_id=${encodeURIComponent(record.analysis_id)}`;
                linkCell.append(link);
                row.append(linkCell);
                return row;
            }));
            emptyState.hidden = items.length > 0;
        } catch (error) {
            tableBody.replaceChildren();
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

async function initAnalyticsPage() {
    const refreshButton = document.getElementById("refreshAnalytics");
    if (!refreshButton) return;

    function renderBars(container, emptyMessage, data, activity = false) {
        const empty = document.getElementById(emptyMessage);
        container.replaceChildren();
        if (!data.length) {
            empty.hidden = false;
            return;
        }
        empty.hidden = true;
        const maximum = Math.max(...data.map((item) => item.count), 1);
        data.forEach((item) => {
            const row = makeElement("div", activity ? "activity-row" : "bar-row");
            const label = makeElement("span", "", item.label || item.date);
            const track = makeElement("div", "bar-track");
            const fill = makeElement("div", "bar-fill");
            fill.style.width = `${(item.count / maximum) * 100}%`;
            track.append(fill);
            row.append(label, track, makeElement("span", "bar-count", String(item.count)));
            container.append(row);
        });
    }

    async function load() {
        refreshButton.disabled = true;
        try {
            const data = await requestJson("/api/analytics");
            document.getElementById("metricAnalyses").textContent = data.completed_analyses;
            document.getElementById("metricImages").textContent = data.images_analyzed;
            document.getElementById("metricVideos").textContent = data.videos_analyzed;
            document.getElementById("metricDetections").textContent = data.total_detections;
            document.getElementById("metricViolations").textContent = data.total_violations;
            renderBars(document.getElementById("classChart"), "classEmpty", data.class_distribution);
            renderBars(document.getElementById("activityChart"), "activityEmpty", data.activity, true);
        } catch (error) {
            document.querySelectorAll(".chart-empty").forEach((element) => {
                element.hidden = false;
                element.textContent = error.message;
            });
        } finally {
            refreshButton.disabled = false;
        }
    }

    refreshButton.addEventListener("click", load);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) load();
    });
    await load();
}

setActiveNavigation();
refreshSystemStatus();
if (pageName === "home") initHomePage();
if (pageName === "upload") initUploadPage();
if (pageName === "workflow") initWorkflowPage();
if (pageName === "results") initResultsPage();
if (pageName === "analytics") initAnalyticsPage();

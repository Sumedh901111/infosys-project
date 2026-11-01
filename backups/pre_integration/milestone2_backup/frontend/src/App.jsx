import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Command,
  File,
  FileCheck2,
  FileSearch,
  FileText,
  Files,
  FileUp,
  Filter,
  FolderOpen,
  Gauge,
  HardDrive,
  LayoutDashboard,
  LoaderCircle,
  Menu,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import "./App.css";

const API = "http://127.0.0.1:8000";
const MAX_FILE_SIZE = 20 * 1024 * 1024;
const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".txt"];

const NAVIGATION = [
  { label: "Overview", icon: LayoutDashboard, page: "overview" },
  { label: "Documents", icon: Files, page: "documents" },
  { label: "Knowledge Search", icon: FileSearch, page: "search" },
];

function getFileName(document) {
  return (
    document?.filename ||
    document?.stored_name ||
    document?.original_filename ||
    document?.name ||
    document?.file_name ||
    "Untitled document"
  );
}

function getStoredName(document) {
  return (
    document?.stored_name ||
    document?.filename ||
    document?.file_name ||
    document?.name ||
    ""
  );
}

function getFileSize(document) {
  return Number(
    document?.size_bytes ??
      document?.size ??
      document?.file_size ??
      document?.bytes ??
      0
  );
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function extensionOf(filename = "") {
  return filename.toLowerCase().match(/\.[^.]+$/)?.[0] || "";
}

function FileTypeIcon({ filename, size = 20 }) {
  const extension = extensionOf(filename);

  return (
    <span className={`file-type-icon ${extension.replace(".", "") || "file"}`}>
      {extension === ".pdf" ? (
        <FileText size={size} />
      ) : extension === ".docx" ? (
        <File size={size} />
      ) : (
        <FileText size={size} />
      )}
    </span>
  );
}

function getErrorMessage(error, fallback) {
  if (error instanceof TypeError) {
    return "Cannot connect to the backend. Start the FastAPI server on port 8000.";
  }
  return error?.message || fallback;
}

function App() {
  const [page, setPage] = useState("overview");
  const [documents, setDocuments] = useState([]);
  const [query, setQuery] = useState("");
  const [searchResults, setSearchResults] = useState([]);
  const [searchSubmitted, setSearchSubmitted] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [category, setCategory] = useState("Technical Manual");
  const [dragging, setDragging] = useState(false);
  const [loadingDocuments, setLoadingDocuments] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [searching, setSearching] = useState(false);
  const [processingName, setProcessingName] = useState("");
  const [message, setMessage] = useState(null);
  const [selectedDocument, setSelectedDocument] = useState(null);
  const [documentContent, setDocumentContent] = useState(null);
  const [loadingContent, setLoadingContent] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [repositoryFilter, setRepositoryFilter] = useState("all");
  const [health, setHealth] = useState("checking");
  const inputRef = useRef(null);
  const searchRef = useRef(null);

  const showMessage = useCallback((type, text) => {
    setMessage({ type, text });
  }, []);

  const loadDocuments = useCallback(async () => {
    setLoadingDocuments(true);

    try {
      const response = await fetch(`${API}/api/documents`);
      if (!response.ok) {
        throw new Error(`Could not load documents (${response.status}).`);
      }

      const data = await response.json();
      const items = Array.isArray(data)
        ? data
        : data.documents || data.files || [];

      setDocuments(items);
      setHealth("online");
    } catch (error) {
      setHealth("offline");
      showMessage("error", getErrorMessage(error, "Could not load documents."));
    } finally {
      setLoadingDocuments(false);
    }
  }, [showMessage]);

  const checkBackend = useCallback(async () => {
    try {
      const response = await fetch(`${API}/`);
      setHealth(response.ok ? "online" : "offline");
    } catch {
      setHealth("offline");
    }
  }, []);

  useEffect(() => {
    loadDocuments();
    checkBackend();
  }, [loadDocuments, checkBackend]);

  useEffect(() => {
    if (!message) return undefined;
    const timeout = setTimeout(() => setMessage(null), 5500);
    return () => clearTimeout(timeout);
  }, [message]);

  const totalStorage = useMemo(
    () => documents.reduce((sum, document) => sum + getFileSize(document), 0),
    [documents]
  );

  const filteredDocuments = useMemo(() => {
    const term = query.trim().toLowerCase();

    return documents.filter((document) => {
      const filename = getFileName(document).toLowerCase();
      const matchesText = !term || filename.includes(term);
      const extension = extensionOf(filename);
      const matchesType =
        repositoryFilter === "all" ||
        (repositoryFilter === "pdf" && extension === ".pdf") ||
        (repositoryFilter === "docx" && extension === ".docx") ||
        (repositoryFilter === "txt" && extension === ".txt");

      return matchesText && matchesType;
    });
  }, [documents, query, repositoryFilter]);

  const extractedCount = useMemo(
    () =>
      documents.filter(
        (document) =>
          document?.processed === true ||
          document?.extracted === true ||
          document?.processing_status === "completed" ||
          document?.status === "completed"
      ).length,
    [documents]
  );

  function selectFile(file) {
    if (!file) return;

    const extension = extensionOf(file.name);

    if (!ACCEPTED_EXTENSIONS.includes(extension)) {
      showMessage("error", "Unsupported file type. Upload a PDF, DOCX, or TXT file.");
      return;
    }

    if (file.size > MAX_FILE_SIZE) {
      showMessage("error", "This file exceeds the 20 MB upload limit.");
      return;
    }

    setSelectedFile(file);
    setMessage(null);
  }

  function handleFileInput(event) {
    selectFile(event.target.files?.[0]);
    event.target.value = "";
  }

  function handleDrop(event) {
    event.preventDefault();
    setDragging(false);
    selectFile(event.dataTransfer.files?.[0]);
  }

  async function uploadDocument() {
    if (!selectedFile) {
      showMessage("error", "Choose a document before uploading.");
      return;
    }

    setUploading(true);
    setMessage(null);

    try {
      const formData = new FormData();
      formData.append("file", selectedFile);

      // Keep this request compatible with the existing backend.
      const response = await fetch(`${API}/api/documents/upload`, {
        method: "POST",
        body: formData,
      });

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || data.message || `Upload failed (${response.status}).`
        );
      }

      const uploadedName =
        data.filename ||
        data.stored_name ||
        data.document?.filename ||
        selectedFile.name;

      setSelectedFile(null);
      await loadDocuments();
      showMessage("success", `${uploadedName} uploaded successfully.`);
      setPage("documents");
    } catch (error) {
      showMessage("error", getErrorMessage(error, "Upload failed."));
    } finally {
      setUploading(false);
    }
  }

  async function runSearch(event) {
    event?.preventDefault();
    const term = query.trim();

    if (!term) {
      showMessage("error", "Enter a keyword to search extracted document text.");
      searchRef.current?.focus();
      return;
    }

    setPage("search");
    setSearching(true);
    setSearchSubmitted(true);
    setSearchResults([]);
    setMessage(null);

    try {
      const response = await fetch(
        `${API}/api/search?q=${encodeURIComponent(term)}`
      );
      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || data.message || `Search failed (${response.status}).`
        );
      }

      const results = Array.isArray(data)
        ? data
        : data.results || data.matches || [];

      setSearchResults(results);
    } catch (error) {
      showMessage("error", getErrorMessage(error, "Search failed."));
    } finally {
      setSearching(false);
    }
  }

  async function extractDocument(document) {
    const storedName = getStoredName(document);

    if (!storedName) {
      showMessage(
        "error",
        "The backend response did not include a stored filename for this document."
      );
      return;
    }

    setProcessingName(storedName);
    setMessage(null);

    try {
      const response = await fetch(
        `${API}/api/documents/${encodeURIComponent(storedName)}/extract`,
        { method: "POST" }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || data.message || `Extraction failed (${response.status}).`
        );
      }

      showMessage(
        "success",
        `Text extraction completed for ${getFileName(document)}.`
      );

      await loadDocuments();
      await openDocument(document, true);
    } catch (error) {
      showMessage("error", getErrorMessage(error, "Text extraction failed."));
    } finally {
      setProcessingName("");
    }
  }

  async function openDocument(document, alreadyExtracted = false) {
    const storedName = getStoredName(document);

    if (!storedName) {
      showMessage("error", "Could not identify this document.");
      return;
    }

    setSelectedDocument(document);
    setDocumentContent(null);
    setLoadingContent(true);

    try {
      if (!alreadyExtracted) {
        const response = await fetch(
          `${API}/api/documents/${encodeURIComponent(storedName)}/text`
        );
        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
          throw new Error(
            data.detail ||
              data.message ||
              "Text is not available yet. Run extraction first."
          );
        }

        setDocumentContent(data);
      } else {
        const response = await fetch(
          `${API}/api/documents/${encodeURIComponent(storedName)}/text`
        );
        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
          throw new Error(data.detail || "Extraction finished, but text could not be loaded.");
        }

        setDocumentContent(data);
      }
    } catch (error) {
      showMessage("error", getErrorMessage(error, "Could not open document text."));
      setSelectedDocument(null);
    } finally {
      setLoadingContent(false);
    }
  }

  function openSearchResult(result) {
    const resultFilename =
      result.filename ||
      result.stored_name ||
      result.document ||
      result.file_name;

    const found = documents.find(
      (document) =>
        getStoredName(document) === resultFilename ||
        getFileName(document) === resultFilename
    );

    if (found) {
      openDocument(found);
    } else {
      showMessage(
        "info",
        "Search result found. Run extraction or open the document from the repository to view its full text."
      );
    }
  }

  function navigate(nextPage) {
    setPage(nextPage);
    setMobileSidebarOpen(false);

    if (nextPage === "search") {
      setTimeout(() => searchRef.current?.focus(), 100);
    }
  }

  const pageTitle = {
    overview: "Overview",
    documents: "Document repository",
    search: "Knowledge search",
  }[page];

  const pageDescription = {
    overview: "Your document intelligence workspace at a glance.",
    documents: "Manage, process, and explore your uploaded documents.",
    search: "Find relevant information across your extracted documents.",
  }[page];

  return (
    <div className="app-shell">
      {mobileSidebarOpen && (
        <button
          className="mobile-overlay"
          aria-label="Close navigation"
          onClick={() => setMobileSidebarOpen(false)}
        />
      )}

      <aside className={`sidebar ${mobileSidebarOpen ? "sidebar-open" : ""}`}>
        <div className="brand">
          <div className="brand-mark">
            <ShieldCheck size={23} strokeWidth={2.4} />
          </div>
          <div className="brand-copy">
            <span className="brand-name">DocuMind</span>
            <span className="brand-subtitle">DOCUMENT INTELLIGENCE</span>
          </div>
          <button
            className="icon-button sidebar-close"
            onClick={() => setMobileSidebarOpen(false)}
            aria-label="Close sidebar"
          >
            <X size={19} />
          </button>
        </div>

        <div className="workspace-switcher">
          <div className="workspace-avatar">M2</div>
          <div className="workspace-info">
            <strong>Milestone 2</strong>
            <span>Knowledge workspace</span>
          </div>
          <ChevronDown size={16} className="muted-icon" />
        </div>

        <div className="nav-label">WORKSPACE</div>
        <nav className="main-nav" aria-label="Main navigation">
          {NAVIGATION.map(({ label, icon: Icon, page: target }) => (
            <button
              key={target}
              className={`nav-item ${page === target ? "active" : ""}`}
              onClick={() => navigate(target)}
            >
              <Icon size={19} strokeWidth={1.9} />
              <span>{label}</span>
              {target === "documents" && documents.length > 0 && (
                <span className="nav-count">{documents.length}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-divider" />

        <div className="nav-label">QUICK ACTIONS</div>
        <button
          className="nav-item"
          onClick={() => {
            navigate("overview");
            setTimeout(() => inputRef.current?.click(), 100);
          }}
        >
          <FileUp size={19} strokeWidth={1.9} />
          <span>Upload document</span>
        </button>
        <button className="nav-item" onClick={() => navigate("search")}>
          <Search size={19} strokeWidth={1.9} />
          <span>Search content</span>
        </button>

        <div className="sidebar-bottom">
          <div className="storage-card">
            <div className="storage-heading">
              <HardDrive size={17} />
              <span>Local storage</span>
            </div>
            <div className="storage-amount">{formatBytes(totalStorage)}</div>
            <div className="storage-caption">
              Across {documents.length} document{documents.length === 1 ? "" : "s"}
            </div>
            <div className="storage-track">
              <span
                style={{
                  width: `${Math.min((totalStorage / (100 * 1024 * 1024)) * 100, 100)}%`,
                }}
              />
            </div>
            <div className="storage-footnote">Backend-managed files</div>
          </div>

          <div className="connection-status">
            <span
              className={`status-dot ${
                health === "online"
                  ? "status-online"
                  : health === "offline"
                    ? "status-offline"
                    : "status-checking"
              }`}
            />
            <span>
              {health === "online"
                ? "Backend connected"
                : health === "offline"
                  ? "Backend disconnected"
                  : "Checking connection"}
            </span>
            <button
              className="status-refresh"
              onClick={checkBackend}
              aria-label="Check backend connection"
              title="Check connection"
            >
              <RefreshCw size={13} />
            </button>
          </div>

          <div className="profile-row">
            <div className="profile-avatar">DM</div>
            <div className="profile-copy">
              <strong>Document workspace</strong>
              <span>Local environment</span>
            </div>
            <Activity size={17} className="muted-icon" />
          </div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="icon-button mobile-menu"
              onClick={() => setMobileSidebarOpen(true)}
              aria-label="Open navigation"
            >
              <Menu size={21} />
            </button>
            <div className="breadcrumb">
              <span>Workspace</span>
              <span className="breadcrumb-separator">/</span>
              <strong>{pageTitle}</strong>
            </div>
          </div>

          <div className="topbar-actions">
            <div className="environment-pill">
              <span className="environment-dot" />
              Local environment
            </div>
            <button
              className="icon-button topbar-refresh"
              title="Refresh documents"
              aria-label="Refresh documents"
              onClick={loadDocuments}
            >
              <RefreshCw size={17} />
            </button>
            <div className="topbar-avatar">DM</div>
          </div>
        </header>

        <div className="page-content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">
                <Sparkles size={14} />
                DOCUMENT INTELLIGENCE PLATFORM
              </div>
              <h1>{pageTitle}</h1>
              <p>{pageDescription}</p>
            </div>
            <button
              className="primary-button heading-upload"
              onClick={() => {
                navigate("overview");
                setTimeout(() => inputRef.current?.click(), 50);
              }}
            >
              <Upload size={17} />
              Upload document
            </button>
          </div>

          {message && (
            <div className={`toast toast-${message.type}`} role="status">
              {message.type === "success" ? (
                <CheckCircle2 size={18} />
              ) : message.type === "info" ? (
                <AlertCircle size={18} />
              ) : (
                <AlertCircle size={18} />
              )}
              <span>{message.text}</span>
              <button
                className="toast-close"
                onClick={() => setMessage(null)}
                aria-label="Dismiss notification"
              >
                <X size={16} />
              </button>
            </div>
          )}

          {page === "overview" && (
            <OverviewPage
              documents={documents}
              totalStorage={totalStorage}
              extractedCount={extractedCount}
              loadingDocuments={loadingDocuments}
              selectedFile={selectedFile}
              setSelectedFile={setSelectedFile}
              category={category}
              setCategory={setCategory}
              dragging={dragging}
              setDragging={setDragging}
              inputRef={inputRef}
              handleFileInput={handleFileInput}
              handleDrop={handleDrop}
              uploadDocument={uploadDocument}
              uploading={uploading}
              selectFile={selectFile}
              navigate={navigate}
              openDocument={openDocument}
              extractDocument={extractDocument}
              processingName={processingName}
            />
          )}

          {page === "documents" && (
            <DocumentsPage
              documents={filteredDocuments}
              allDocumentsCount={documents.length}
              loading={loadingDocuments}
              query={query}
              setQuery={setQuery}
              repositoryFilter={repositoryFilter}
              setRepositoryFilter={setRepositoryFilter}
              openDocument={openDocument}
              extractDocument={extractDocument}
              processingName={processingName}
              navigate={navigate}
            />
          )}

          {page === "search" && (
            <SearchPage
              query={query}
              setQuery={setQuery}
              searchRef={searchRef}
              runSearch={runSearch}
              searching={searching}
              searchSubmitted={searchSubmitted}
              searchResults={searchResults}
              openSearchResult={openSearchResult}
            />
          )}

          <footer className="app-footer">
            <span>
              <span className="footer-mark">
                <ShieldCheck size={14} />
              </span>
              DocuMind <span className="footer-divider">·</span> Milestone 2
            </span>
            <span className="footer-right">
              <span className={`footer-status ${health === "online" ? "is-online" : ""}`} />
              {health === "online" ? "All systems operational" : "API connection status"}
            </span>
          </footer>
        </div>
      </main>

      {selectedDocument && (
        <DocumentModal
          document={selectedDocument}
          content={documentContent}
          loading={loadingContent}
          onClose={() => {
            setSelectedDocument(null);
            setDocumentContent(null);
          }}
          onExtract={() => extractDocument(selectedDocument)}
          extracting={processingName === getStoredName(selectedDocument)}
        />
      )}
    </div>
  );
}

function OverviewPage({
  documents,
  totalStorage,
  extractedCount,
  loadingDocuments,
  selectedFile,
  setSelectedFile,
  category,
  setCategory,
  dragging,
  setDragging,
  inputRef,
  handleFileInput,
  handleDrop,
  uploadDocument,
  uploading,
  selectFile,
  navigate,
  openDocument,
  extractDocument,
  processingName,
}) {
  const recentDocuments = [...documents].slice(-5).reverse();

  return (
    <>
      <section className="stats-grid">
        <StatCard
          icon={Files}
          iconClass="stat-purple"
          label="Total documents"
          value={loadingDocuments ? "…" : documents.length}
          caption="Files in your repository"
        />
        <StatCard
          icon={FileCheck2}
          iconClass="stat-green"
          label="Extracted documents"
          value={loadingDocuments ? "…" : extractedCount}
          caption="Documents marked as processed"
        />
        <StatCard
          icon={HardDrive}
          iconClass="stat-blue"
          label="Storage used"
          value={formatBytes(totalStorage)}
          caption="Total uploaded file size"
        />
        <StatCard
          icon={Gauge}
          iconClass="stat-orange"
          label="Supported formats"
          value="03"
          caption="PDF · DOCX · TXT"
        />
      </section>

      <section className="content-grid">
        <div className="panel upload-panel">
          <div className="panel-heading">
            <div>
              <h2>Upload documents</h2>
              <p>Add files to your searchable knowledge base.</p>
            </div>
            <span className="heading-icon">
              <FileUp size={19} />
            </span>
          </div>

          <input
            ref={inputRef}
            type="file"
            accept=".pdf,.docx,.txt"
            hidden
            onChange={handleFileInput}
          />

          <div
            className={`dropzone ${dragging ? "dropzone-active" : ""} ${
              selectedFile ? "dropzone-selected" : ""
            }`}
            onDragOver={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
            onClick={() => !selectedFile && inputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(event) => {
              if (
                !selectedFile &&
                (event.key === "Enter" || event.key === " ")
              ) {
                event.preventDefault();
                inputRef.current?.click();
              }
            }}
          >
            {selectedFile ? (
              <>
                <div className="dropzone-icon selected-file-icon">
                  <FileTypeIcon filename={selectedFile.name} size={25} />
                </div>
                <h3>{selectedFile.name}</h3>
                <p>{formatBytes(selectedFile.size)} · Ready to upload</p>
                <button
                  className="text-button remove-file"
                  onClick={(event) => {
                    event.stopPropagation();
                    setSelectedFile(null);
                  }}
                >
                  <X size={14} />
                  Remove selected file
                </button>
              </>
            ) : (
              <>
                <div className="dropzone-icon">
                  <Upload size={25} />
                </div>
                <h3>Drop your file here</h3>
                <p>or click below to browse from your computer</p>
                <button
                  type="button"
                  className="secondary-button browse-button"
                  onClick={(event) => {
                    event.stopPropagation();
                    inputRef.current?.click();
                  }}
                >
                  <FolderOpen size={16} />
                  Browse files
                </button>
              </>
            )}
            <span className="dropzone-limit">Maximum file size: 20 MB</span>
          </div>

          <div className="upload-options">
            <label htmlFor="document-category">Document category</label>
            <div className="select-wrap">
              <select
                id="document-category"
                value={category}
                onChange={(event) => setCategory(event.target.value)}
              >
                <option>Technical Manual</option>
                <option>Company Manual</option>
                <option>Inspection Report</option>
                <option>SOP / Safety Document</option>
                <option>Other</option>
              </select>
              <ChevronDown size={16} />
            </div>
            <p className="field-hint">
              Category is a frontend label; the existing upload API does not
              receive it.
            </p>
          </div>

          <button
            className="primary-button upload-submit"
            onClick={uploadDocument}
            disabled={!selectedFile || uploading}
          >
            {uploading ? (
              <LoaderCircle size={17} className="spin" />
            ) : (
              <Upload size={17} />
            )}
            {uploading ? "Uploading document…" : "Upload document"}
            {!uploading && <ArrowRight size={16} className="button-arrow" />}
          </button>

          <div className="secure-note">
            <ShieldCheck size={15} />
            <span>Files are stored by your local backend.</span>
          </div>
        </div>

        <div className="right-column">
          <div className="panel processing-panel">
            <div className="panel-heading compact-heading">
              <div>
                <h2>Document workflow</h2>
                <p>From file to searchable text</p>
              </div>
              <span className="heading-icon">
                <Activity size={19} />
              </span>
            </div>

            <div className="workflow-list">
              <WorkflowStep
                number="01"
                icon={FileUp}
                title="Upload document"
                description="Add PDF, DOCX, or TXT files"
                status="Ready"
                statusClass="workflow-ready"
              />
              <WorkflowStep
                number="02"
                icon={FileSearch}
                title="Extract text"
                description="Process the file into readable text"
                status="On demand"
                statusClass="workflow-wait"
              />
              <WorkflowStep
                number="03"
                icon={Search}
                title="Search knowledge"
                description="Find keywords in extracted content"
                status="On demand"
                statusClass="workflow-wait"
              />
            </div>

            <div className="workflow-note">
              <AlertCircle size={15} />
              <span>
                Extraction and keyword search use your existing backend APIs.
              </span>
            </div>
          </div>

          <div className="tip-card">
            <div className="tip-icon">
              <Sparkles size={19} />
            </div>
            <div>
              <h3>Make your documents useful</h3>
              <p>
                Extract text from an uploaded file, then use Knowledge Search
                to find matching words and page snippets.
              </p>
              <button
                className="text-button tip-link"
                onClick={() => navigate("search")}
              >
                Explore knowledge search <ArrowRight size={15} />
              </button>
            </div>
          </div>
        </div>
      </section>

      <section className="panel recent-panel">
        <div className="panel-heading recent-heading">
          <div>
            <h2>Recent documents</h2>
            <p>Your latest files in the repository.</p>
          </div>
          <button
            className="secondary-button view-all-button"
            onClick={() => navigate("documents")}
          >
            View repository <ArrowRight size={15} />
          </button>
        </div>

        {loadingDocuments ? (
          <LoadingState label="Loading your documents…" />
        ) : recentDocuments.length === 0 ? (
          <EmptyState
            icon={Files}
            title="No documents yet"
            description="Upload your first PDF, DOCX, or TXT file to get started."
          />
        ) : (
          <div className="recent-list">
            {recentDocuments.map((document, index) => {
              const filename = getFileName(document);
              const storedName = getStoredName(document);
              const extracting = processingName === storedName;

              return (
                <div className="recent-row" key={`${storedName}-${index}`}>
                  <FileTypeIcon filename={filename} />
                  <button
                    className="document-name-button"
                    onClick={() => openDocument(document)}
                  >
                    <strong>{filename}</strong>
                    <span>{formatBytes(getFileSize(document))}</span>
                  </button>
                  <span className="file-status status-neutral">
                    <Clock3 size={13} />
                    Stored
                  </span>
                  <button
                    className="small-action-button"
                    disabled={extracting}
                    onClick={() => extractDocument(document)}
                  >
                    {extracting ? (
                      <LoaderCircle size={15} className="spin" />
                    ) : (
                      <FileSearch size={15} />
                    )}
                    Extract
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </>
  );
}

function StatCard({ icon: Icon, iconClass, label, value, caption }) {
  return (
    <div className="stat-card">
      <div className={`stat-icon ${iconClass}`}>
        <Icon size={20} strokeWidth={2} />
      </div>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      <div className="stat-caption">{caption}</div>
    </div>
  );
}

function WorkflowStep({
  number,
  icon: Icon,
  title,
  description,
  status,
  statusClass,
}) {
  return (
    <div className="workflow-step">
      <div className="workflow-number">{number}</div>
      <div className="workflow-icon">
        <Icon size={18} />
      </div>
      <div className="workflow-copy">
        <strong>{title}</strong>
        <span>{description}</span>
      </div>
      <span className={`workflow-status ${statusClass}`}>{status}</span>
    </div>
  );
}

function DocumentsPage({
  documents,
  allDocumentsCount,
  loading,
  query,
  setQuery,
  repositoryFilter,
  setRepositoryFilter,
  openDocument,
  extractDocument,
  processingName,
  navigate,
}) {
  return (
    <section className="panel repository-panel">
      <div className="panel-heading repository-heading">
        <div>
          <h2>All documents</h2>
          <p>
            {allDocumentsCount} document{allDocumentsCount === 1 ? "" : "s"}{" "}
            stored in your local repository.
          </p>
        </div>
        <div className="repository-heading-icon">
          <Files size={20} />
        </div>
      </div>

      <div className="repository-toolbar">
        <div className="search-input-wrap repository-search">
          <Search size={17} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter by filename…"
            aria-label="Filter documents by filename"
          />
          {query && (
            <button
              className="input-clear"
              onClick={() => setQuery("")}
              aria-label="Clear filename filter"
            >
              <X size={15} />
            </button>
          )}
        </div>

        <div className="filter-wrap">
          <Filter size={16} />
          <select
            value={repositoryFilter}
            onChange={(event) => setRepositoryFilter(event.target.value)}
            aria-label="Filter by file type"
          >
            <option value="all">All formats</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="txt">TXT</option>
          </select>
          <ChevronDown size={14} />
        </div>
      </div>

      {loading ? (
        <LoadingState label="Loading repository…" />
      ) : documents.length === 0 ? (
        <EmptyState
          icon={FolderOpen}
          title="No matching documents"
          description={
            allDocumentsCount
              ? "Try changing the filename search or file type filter."
              : "Upload a document to see it listed here."
          }
          actionLabel={allDocumentsCount ? "Clear filters" : "Go to upload"}
          onAction={() => {
            if (allDocumentsCount) {
              setQuery("");
              setRepositoryFilter("all");
            } else {
              navigate("overview");
            }
          }}
        />
      ) : (
        <div className="table-scroll">
          <table className="documents-table">
            <thead>
              <tr>
                <th>DOCUMENT</th>
                <th>TYPE</th>
                <th>SIZE</th>
                <th>STATUS</th>
                <th className="actions-column">ACTIONS</th>
              </tr>
            </thead>
            <tbody>
              {documents.map((document, index) => {
                const filename = getFileName(document);
                const storedName = getStoredName(document);
                const extension = extensionOf(filename).replace(".", "").toUpperCase();
                const extracting = processingName === storedName;
                const processed =
                  document?.processed === true ||
                  document?.extracted === true ||
                  document?.processing_status === "completed" ||
                  document?.status === "completed";

                return (
                  <tr key={`${storedName}-${index}`}>
                    <td>
                      <button
                        className="table-document"
                        onClick={() => openDocument(document)}
                      >
                        <FileTypeIcon filename={filename} size={19} />
                        <span>
                          <strong title={filename}>{filename}</strong>
                          <small>Local document</small>
                        </span>
                      </button>
                    </td>
                    <td>
                      <span className={`extension-pill ext-${extension.toLowerCase()}`}>
                        {extension || "FILE"}
                      </span>
                    </td>
                    <td className="size-cell">{formatBytes(getFileSize(document))}</td>
                    <td>
                      <span
                        className={`file-status ${
                          processed ? "status-complete" : "status-neutral"
                        }`}
                      >
                        {processed ? (
                          <CheckCircle2 size={14} />
                        ) : (
                          <Clock3 size={14} />
                        )}
                        {processed ? "Extracted" : "Stored"}
                      </span>
                    </td>
                    <td>
                      <div className="table-actions">
                        <button
                          className="table-icon-button"
                          title="View extracted text"
                          aria-label={`View ${filename}`}
                          onClick={() => openDocument(document)}
                        >
                          <BookOpen size={16} />
                        </button>
                        <button
                          className="table-icon-button extract-action"
                          title="Extract text"
                          aria-label={`Extract ${filename}`}
                          disabled={extracting}
                          onClick={() => extractDocument(document)}
                        >
                          {extracting ? (
                            <LoaderCircle size={16} className="spin" />
                          ) : (
                            <FileSearch size={16} />
                          )}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="repository-footer">
        <span>
          Showing {documents.length} of {allDocumentsCount} document
          {allDocumentsCount === 1 ? "" : "s"}
        </span>
        <span className="repository-footer-note">
          <ShieldCheck size={14} />
          Stored by local backend
        </span>
      </div>
    </section>
  );
}

function SearchPage({
  query,
  setQuery,
  searchRef,
  runSearch,
  searching,
  searchSubmitted,
  searchResults,
  openSearchResult,
}) {
  return (
    <>
      <section className="search-hero">
        <div className="search-hero-icon">
          <FileSearch size={25} />
        </div>
        <h2>Find knowledge in your documents</h2>
        <p>
          Search for a word or phrase across text extracted from your uploaded
          documents.
        </p>

        <form className="knowledge-search-form" onSubmit={runSearch}>
          <Search size={20} />
          <input
            ref={searchRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Try “YOLOv8”, “safety”, or “inspection”…"
            aria-label="Search extracted document text"
          />
          {query && (
            <button
              type="button"
              className="search-clear"
              onClick={() => setQuery("")}
              aria-label="Clear search"
            >
              <X size={16} />
            </button>
          )}
          <button type="submit" className="primary-button search-submit" disabled={searching}>
            {searching ? (
              <LoaderCircle size={17} className="spin" />
            ) : (
              <Search size={17} />
            )}
            Search
          </button>
        </form>

        <div className="search-hero-footnote">
          <ShieldCheck size={14} />
          Search runs against your locally stored extracted text.
        </div>
      </section>

      <section className="panel search-results-panel">
        <div className="panel-heading search-results-heading">
          <div>
            <h2>{searchSubmitted ? "Search results" : "Get started"}</h2>
            <p>
              {searchSubmitted
                ? `Matches returned by your document search API.`
                : "Enter a keyword above to find matching document snippets."}
            </p>
          </div>
          {searchSubmitted && !searching && (
            <span className="results-count">
              {searchResults.length} result{searchResults.length === 1 ? "" : "s"}
            </span>
          )}
        </div>

        {searching ? (
          <LoadingState label="Searching extracted documents…" />
        ) : !searchSubmitted ? (
          <EmptyState
            icon={Search}
            title="Your knowledge search starts here"
            description="Upload a document, extract its text, and search for a keyword or phrase."
          />
        ) : searchResults.length === 0 ? (
          <EmptyState
            icon={FileSearch}
            title="No matches found"
            description="Try a different keyword or extract text from more documents first."
          />
        ) : (
          <div className="search-results-list">
            {searchResults.map((result, index) => {
              const filename =
                result.filename ||
                result.stored_name ||
                result.document ||
                result.file_name ||
                "Document";
              const pageNumber =
                result.page ?? result.page_number ?? result.page_num;
              const snippet =
                result.snippet ||
                result.text ||
                result.content ||
                result.excerpt ||
                "A matching result was returned by the search API.";

              return (
                <button
                  className="search-result-card"
                  key={`${filename}-${pageNumber ?? "x"}-${index}`}
                  onClick={() => openSearchResult(result)}
                >
                  <div className="result-file-icon">
                    <FileText size={19} />
                  </div>
                  <div className="result-content">
                    <div className="result-meta">
                      <span>{filename}</span>
                      {pageNumber !== undefined && pageNumber !== null && (
                        <span className="result-page">Page {pageNumber}</span>
                      )}
                    </div>
                    <p>{snippet}</p>
                    <span className="result-open">
                      Open document details <ArrowRight size={14} />
                    </span>
                  </div>
                  <ArrowRight size={17} className="result-arrow" />
                </button>
              );
            })}
          </div>
        )}
      </section>

      <div className="search-method-note">
        <div className="method-note-icon">
          <Command size={18} />
        </div>
        <div>
          <strong>Keyword-based search</strong>
          <p>
            Results come from the existing `/api/search` endpoint. This version
            performs keyword matching, not vector-based semantic search or
            generative AI answers.
          </p>
        </div>
      </div>
    </>
  );
}

function DocumentModal({
  document,
  content,
  loading,
  onClose,
  onExtract,
  extracting,
}) {
  const filename = getFileName(document);

  const extractedText =
    typeof content === "string"
      ? content
      : content?.text ||
        content?.extracted_text ||
        content?.content ||
        content?.full_text ||
        content?.data?.text ||
        "";

  const pages = content?.pages;
  const pageCount =
    content?.page_count ??
    content?.total_pages ??
    (Array.isArray(pages) ? pages.length : null);

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <section
        className="document-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`Document details: ${filename}`}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="modal-header">
          <div className="modal-file-heading">
            <FileTypeIcon filename={filename} size={22} />
            <div>
              <h2>{filename}</h2>
              <p>{formatBytes(getFileSize(document))} · Document details</p>
            </div>
          </div>
          <button className="icon-button" onClick={onClose} aria-label="Close document">
            <X size={20} />
          </button>
        </header>

        <div className="modal-toolbar">
          <div className="modal-info-pills">
            <span className="modal-info-pill">
              <FileText size={14} />
              {extensionOf(filename).replace(".", "").toUpperCase() || "FILE"}
            </span>
            {pageCount !== null && pageCount !== undefined && (
              <span className="modal-info-pill">
                <BookOpen size={14} />
                {pageCount} pages
              </span>
            )}
            {content?.character_count !== undefined && (
              <span className="modal-info-pill">
                {content.character_count.toLocaleString()} characters
              </span>
            )}
          </div>
          <button
            className="secondary-button modal-extract-button"
            onClick={onExtract}
            disabled={extracting}
          >
            {extracting ? (
              <LoaderCircle size={15} className="spin" />
            ) : (
              <RefreshCw size={15} />
            )}
            Extract text
          </button>
        </div>

        <div className="modal-content">
          {loading ? (
            <LoadingState label="Loading extracted text…" />
          ) : extractedText ? (
            <pre className="extracted-text">{extractedText}</pre>
          ) : Array.isArray(pages) && pages.length > 0 ? (
            <div className="extracted-pages">
              {pages.map((page, index) => (
                <section className="extracted-page" key={index}>
                  <div className="extracted-page-label">
                    Page {page.page ?? page.page_number ?? index + 1}
                  </div>
                  <pre>{page.text || page.content || JSON.stringify(page, null, 2)}</pre>
                </section>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={BookOpen}
              title="No extracted text available"
              description="Run text extraction to process this file before viewing or searching its contents."
              actionLabel="Extract text"
              onAction={onExtract}
            />
          )}
        </div>

        {content && (
          <footer className="modal-footer">
            <span>
              <Check size={14} />
              Loaded from the document text API
            </span>
            <button
              className="text-button"
              onClick={() => {
                const text = extractedText || JSON.stringify(content, null, 2);
                const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
                const url = URL.createObjectURL(blob);
                const link = window.document.createElement("a");
                link.href = url;
                link.download = `${filename.replace(/\.[^.]+$/, "")}-extracted.txt`;
                link.click();
                URL.revokeObjectURL(url);
              }}
            >
              <ArrowDownToLine size={15} />
              Download text
            </button>
          </footer>
        )}
      </section>
    </div>
  );
}

function LoadingState({ label }) {
  return (
    <div className="loading-state">
      <LoaderCircle size={23} className="spin" />
      <span>{label}</span>
    </div>
  );
}

function EmptyState({ icon: Icon, title, description, actionLabel, onAction }) {
  return (
    <div className="empty-state">
      <div className="empty-state-icon">
        <Icon size={24} />
      </div>
      <h3>{title}</h3>
      <p>{description}</p>
      {actionLabel && onAction && (
        <button className="secondary-button empty-action" onClick={onAction}>
          {actionLabel}
        </button>
      )}
    </div>
  );
}

export default App;
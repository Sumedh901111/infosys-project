"use strict";

/**
 * VigilantAI Frontend Authentication Module
 *
 * Handles:
 * - Firebase initialization and auth state
 * - Automatic token refresh and attachment to API requests
 * - User avatar / sign-out UI in the sidebar
 * - Redirect to login if not authenticated (when auth is enabled)
 *
 * Security:
 * - ID tokens are NOT stored in localStorage (XSS risk).
 * - Only minimal user profile info is kept in sessionStorage.
 * - Tokens are fetched fresh from Firebase SDK for each API call.
 * - TODO(security): Consider adding token refresh interval for long sessions.
 */

const VigilantAuth = (function () {
    let _firebaseApp = null;
    let _auth = null;
    let _currentUser = null;
    let _profile = null;
    let _authEnabled = null; // null = unknown, true/false after check
    let _authReadyResolve = null;
    const _authReady = new Promise((resolve) => { _authReadyResolve = resolve; });

    /**
     * Initialise Firebase and set up auth state listener.
     * Silently degrades if Firebase is not configured.
     */
    async function init() {
        // First check if auth is enabled on the backend
        try {
            const resp = await fetch("/api/auth/status");
            if (resp.ok) {
                const data = await resp.json();
                _authEnabled = data.auth_enabled === true;
            } else {
                _authEnabled = false;
            }
        } catch {
            _authEnabled = false;
        }

        if (!_authEnabled) {
            _authReadyResolve(null);
            return;
        }

        // Check if Firebase SDK is loaded
        if (typeof firebase === "undefined") {
            // Load Firebase SDKs dynamically
            try {
                await _loadScript("https://www.gstatic.com/firebasejs/10.12.2/firebase-app-compat.js");
                await _loadScript("https://www.gstatic.com/firebasejs/10.12.2/firebase-auth-compat.js");
            } catch {
                _authEnabled = false;
                _authReadyResolve(null);
                return;
            }
        }

        // Load config
        let config;
        try {
            const resp = await fetch("/firebase-config.json");
            config = await resp.json();
            if (!config.apiKey || config.apiKey === "YOUR_FIREBASE_API_KEY" || !config.projectId) {
                _authEnabled = false;
                _authReadyResolve(null);
                return;
            }
        } catch {
            _authEnabled = false;
            _authReadyResolve(null);
            return;
        }

        try {
            _firebaseApp = firebase.initializeApp({
                apiKey: config.apiKey,
                authDomain: config.authDomain,
                projectId: config.projectId,
            });
            _auth = firebase.auth();
            await _auth.setPersistence(firebase.auth.Auth.Persistence.LOCAL);
        } catch {
            _authEnabled = false;
            _authReadyResolve(null);
            return;
        }

        // Listen for auth state changes
        _auth.onAuthStateChanged(async (user) => {
            _currentUser = user;
            if (user) {
                try {
                    const idToken = await user.getIdToken();
                    const response = await fetch("/api/auth/verify", {
                        method: "POST",
                        headers: { "Authorization": "Bearer " + idToken },
                    });
                    if (!response.ok) throw new Error("Authentication verification failed.");
                    _profile = await response.json();
                } catch {
                    _profile = null;
                }
                if (_profile) {
                    sessionStorage.setItem("vigilantai_user", JSON.stringify(_profile));
                } else {
                    sessionStorage.removeItem("vigilantai_user");
                }
            } else {
                _profile = null;
                sessionStorage.removeItem("vigilantai_user");
            }
            _authReadyResolve(user);
            _renderUserUI();
        });
    }

    function _loadScript(src) {
        return new Promise((resolve, reject) => {
            const script = document.createElement("script");
            script.src = src;
            script.onload = resolve;
            script.onerror = reject;
            document.head.appendChild(script);
        });
    }

    /**
     * Wait until auth state is determined.
     */
    function ready() {
        return _authReady;
    }

    /**
     * Check if authentication is required and redirect if needed.
     * Call this early on protected pages.
     */
    async function requireAuth() {
        await _authReady;
        if (!_authEnabled) {
            const currentPath = window.location.pathname + window.location.search;
            window.location.href = "/login?redirect=" + encodeURIComponent(currentPath);
            return false;
        }

        if (!_currentUser || !_profile) {
            const currentPath = window.location.pathname + window.location.search;
            window.location.href = "/login?redirect=" + encodeURIComponent(currentPath);
            return false;
        }
        return true;
    }

    /**
     * Get a fresh Firebase ID token for API calls.
     * Returns null if auth is disabled or user is not signed in.
     */
    function _authenticationError(message) {
        const error = new Error(message);
        error.name = "AuthenticationError";
        return error;
    }

    async function getIdToken(forceRefresh = false) {
        await _authReady;
        if (!_authEnabled || !_currentUser || !_profile) {
            throw _authenticationError("A verified sign-in is required for this request.");
        }
        try {
            return await _currentUser.getIdToken(forceRefresh);
        } catch (error) {
            throw _authenticationError(error.message || "Your sign-in has expired. Please sign in again.");
        }
    }

    async function authorizedFetch(url, options = {}) {
        const requestUrl = new URL(url, window.location.href);
        const isProtectedRequest = requestUrl.origin === window.location.origin
            && (requestUrl.pathname.startsWith("/api/") || requestUrl.pathname === "/upload");
        if (!isProtectedRequest) {
            return fetch(url, options);
        }

        let token = await getIdToken();
        const sendRequest = (idToken) => {
            const headers = new Headers(options.headers || {});
            headers.set("Authorization", "Bearer " + idToken);
            return fetch(url, { ...options, headers });
        };

        let response = await sendRequest(token);
        if (response.status === 401) {
            token = await getIdToken(true);
            response = await sendRequest(token);
        }
        return response;
    }

    /**
     * Get cached user profile (from sessionStorage).
     */
    function getUserProfile() {
        if (_profile) return _profile;
        try {
            const raw = sessionStorage.getItem("vigilantai_user");
            return raw ? JSON.parse(raw) : null;
        } catch {
            return null;
        }
    }

    /**
     * Sign out the user.
     */
    async function signOut() {
        if (_auth) {
            await _auth.signOut();
        }
        sessionStorage.removeItem("vigilantai_user");
        _currentUser = null;
        // Full page redirect to clear all state
        window.location.href = "/login";
    }

    /**
     * Whether auth is enabled.
     */
    function isEnabled() {
        return _authEnabled === true;
    }

    /**
     * Render user avatar and sign-out button in the sidebar.
     */
    function _renderUserUI() {
        const railFooter = document.querySelector(".rail-footer");
        if (!railFooter) return;

        // Remove existing user UI if present
        const existing = document.getElementById("userAuthSection");
        if (existing) existing.remove();

        if (!_authEnabled || !_currentUser) return;

        const section = document.createElement("div");
        section.id = "userAuthSection";
        section.className = "user-auth-section";

        const avatar = document.createElement("div");
        avatar.className = "user-avatar";

        if (_currentUser.photoURL) {
            const img = document.createElement("img");
            img.src = _currentUser.photoURL;
            img.alt = "User avatar";
            img.referrerPolicy = "no-referrer";
            img.width = 32;
            img.height = 32;
            avatar.appendChild(img);
        } else {
            const initials = document.createElement("span");
            initials.className = "user-initials";
            const name = _currentUser.displayName || _currentUser.email || "U";
            initials.textContent = name.charAt(0).toUpperCase();
            avatar.appendChild(initials);
        }

        const info = document.createElement("div");
        info.className = "user-info";

        const userName = document.createElement("span");
        userName.className = "user-name";
        userName.textContent = _currentUser.displayName || "User";

        const userEmail = document.createElement("span");
        userEmail.className = "user-email";
        userEmail.textContent = _profile?.email || _currentUser.email || "";

        const role = document.createElement("span");
        role.className = "user-role";
        role.textContent = _profile?.role === "admin" ? "Admin" : "User";

        info.appendChild(userName);
        info.appendChild(userEmail);
        info.appendChild(role);

        const signOutBtn = document.createElement("button");
        signOutBtn.type = "button";
        signOutBtn.className = "sign-out-btn";
        signOutBtn.textContent = "Sign out";
        signOutBtn.addEventListener("click", signOut);

        section.appendChild(avatar);
        section.appendChild(info);
        section.appendChild(signOutBtn);

        railFooter.parentNode.insertBefore(section, railFooter);
    }

    return {
        init,
        ready,
        requireAuth,
        getIdToken,
        authorizedFetch,
        getUserProfile,
        signOut,
        isEnabled,
    };
})();

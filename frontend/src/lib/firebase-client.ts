import { getApps, initializeApp } from "firebase/app";
import { getAuth } from "firebase/auth";

const firebaseConfig = {
  apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY || "AIzaSyDjfUjQQPZeU4_ckB9hHFDbghb7qPkNs68",
  authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN || "credonai.firebaseapp.com",
  projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID || "credonai",
  storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET || "credonai.firebasestorage.app",
  messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID || "505775900259",
  appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID || "1:505775900259:web:948a5fd755a49baa23da56",
  measurementId: process.env.NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID || "G-SCCG5E38FC",
};

const hasRequiredConfig =
  !!firebaseConfig.apiKey &&
  !!firebaseConfig.authDomain &&
  !!firebaseConfig.projectId &&
  !!firebaseConfig.appId;

const app = hasRequiredConfig
  ? getApps().length
    ? getApps()[0]
    : initializeApp(firebaseConfig)
  : null;

export const firebaseAuth = app ? getAuth(app) : null;

// NOTE (1 Dec 2026 dead-code audit): the FCM push-notification helpers
// (getFcmReadiness / enableFcmAndGetToken) and the Firestore handle
// (firebaseDb) were removed — their only caller was the deleted old chat
// page (components/chat-page.tsx). The live app uses Firebase Auth only;
// push registration has no live caller. If push returns, re-add them here
// and re-wire the backend /notifications/token endpoint.

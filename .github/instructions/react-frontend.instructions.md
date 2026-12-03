---
applyTo: "frontend/src/**/*.{ts,tsx}"
---
- TypeScript strict. No `any`; model API payloads as types in `api.ts` only.
- Components under about 150 lines; split by responsibility. Server calls only in the api layer or custom hooks, never inline in JSX.
- Every async view handles loading, error and empty states explicitly.
- Accessible by default: labelled inputs, buttons not divs, visible focus, sufficient contrast.
- Styling lives in CSS (or a small design-token file); no scattered inline styles.

# Brand assets

`logo.svg` is the DataForge logo (light version: approved mark plus a white wordmark), shown at the top of the
sidebar and on the sign-in page on the dark navy background. Maximum height 34 px.

To brand a deployment differently, replace `logo.svg` (or add `logo.png` and set
`RECONIX_UI_LOGO_URL=/brand/logo.png`). If no logo file is found, the brand name
(`RECONIX_UI_BRAND_NAME`, default "DataForge") is shown as text.

Kubernetes: mount a replacement logo from a ConfigMap and point `RECONIX_UI_BRAND_DIR` at it
(see docs/DEPLOYMENT.md §6.8), so the image does not need rebuilding.

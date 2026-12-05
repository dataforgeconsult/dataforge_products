# Brand assets

Put your organisation's official logo here as `logo.svg` (or `logo.png` and set
`RECONIX_UI_LOGO_URL=/brand/logo.png`). It is shown at the top of the sidebar and on the sign-in page,
on a dark navy background — use the light/reversed version of the logo, max height 34 px.

Until a logo file is present, the brand name (`RECONIX_UI_BRAND_NAME`, default "Interswitch") is shown as text.

Kubernetes: mount the logo from a ConfigMap and point `RECONIX_UI_BRAND_DIR` at it (see docs/DEPLOYMENT.md §6.8),
so the image does not need rebuilding.

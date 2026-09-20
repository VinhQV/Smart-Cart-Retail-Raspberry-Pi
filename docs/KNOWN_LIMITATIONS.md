# Known V1 limitations

1. The V1 model covers a small, fixed catalog; packaging changes and unseen products are out of distribution.
2. Products mapped to the same visual class must not have multiple unintended active SKUs. In particular, review both barcodes mapped to `sua TH` before testing AI-only add.
3. AI add uses one stable frame for low latency. This is responsive but more sensitive to a brief false detection than a multi-frame policy.
4. Duplicate-class mappings are preserved for barcode removal, but AI-only add still requires the intended active SKU to be unambiguous.
5. The backend URL, USB paths and database credentials are deployment-specific and are intentionally not stored in source control.
6. A successful bounding box only proves visual inference; the terminal/backend result is required to confirm that an item entered the authoritative cart.

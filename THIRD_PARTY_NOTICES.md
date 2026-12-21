# Upstream licenses and source locations

These notices cover the named upstream applications and the upstream Docker recipe. They do not assign a license to original FrappeOtkrytie files or to the image as a whole. The existing copy of each app's licensing material stays in its application directory. Exact revisions and base image digests are in [the build lock](deploy/stack.lock.json).

| Component | Upstream notice | Exact upstream source |
| --- | --- | --- |
| Frappe Framework | MIT; `frappe/LICENSE` | [ecba56a](https://github.com/frappe/frappe/tree/ecba56a120e6b251d74146d4f7727887222973db) |
| ERPNext | GPL version 3; `erpnext/license.txt` | [d227589](https://github.com/frappe/erpnext/tree/d22758970c61af330a666f1e2720eb8ed78750c4) |
| Education | GPL version 3; `education/license.txt` (short notice) | [ab3794d](https://github.com/frappe/education/tree/ab3794da21dfd145825293319f89c746811a15cd) |
| HRMS | GPL version 3; `hrms/license.txt` | [89e50d1](https://github.com/frappe/hrms/tree/89e50d1d9ab6c6e9cc843f38d47b910baf6e88ba) |
| frappe_docker | MIT; upstream `LICENSE` ships as `frappe_docker.LICENSE` beside this notice in the image | [632dc48](https://github.com/frappe/frappe_docker/tree/632dc485163f444c053b75e0195b99503ad84b8b) |

The pinned upstream ERPNext checkout contains the complete GPLv3 text; the short Education marker is not a replacement for that text. Licenses and attribution for bundled transitive components are a separate inventory. Debian/base-image packages and compiled Python or JavaScript dependencies are not covered by this table. Corresponding source, preserved notices, build instructions, and durable recipient access must be verified for the exact artifact **before** any binary distribution. This notice and links alone do not complete that check.

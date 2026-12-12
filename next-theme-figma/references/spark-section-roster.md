# Spark Section Roster

The JSON roster is canonical; this file is generated. Regenerate it with `node <skill-dir>/scripts/theme-figma.js render-roster --write`.

| Design family | Spark section | Status | Tier | Usual classification | Alternates | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| hero | section_hero | shipped | 0 | semantic-rebuild |  |  |
| promo | section_promo_banner | shipped | 0 | semantic-rebuild |  |  |
| sticky | section_promo_banner | shipped | 0 | semantic-rebuild |  | sticky bar |
| text | section_text_block | shipped | 0 | semantic-rebuild |  | standalone heading and rich-text body |
| features | section_value_props | shipped | 0 | semantic-rebuild |  | also covers benefit-card grids: value_props_media image with value_props_style card |
| benefits | section_value_props | shipped | 0 | semantic-rebuild |  | also covers benefit-card grids: value_props_media image with value_props_style card |
| icons | section_value_props | shipped | 0 | semantic-rebuild |  | also covers benefit-card grids: value_props_media image with value_props_style card |
| howto | section_process_steps | shipped | 0 | semantic-rebuild |  | two to five numbered steps (image, title, text) as a row, a list with side numbers, or alternating image and text rows; optional button |
| compare | section_comparison_table | shipped | 0 | semantic-rebuild |  | two or three value columns and up to eight rows; yes and no render a check and a cross, other values as text; one column can be highlighted |
| faq | section_faq | shipped | 0 | semantic-rebuild |  | up to ten question and answer slots as native details/summary; faq_layout stacked or split |
| reviews | section_testimonials | shipped | 0 | semantic-rebuild |  | merchant-authored quotes only, never labelled verified; verified reviews and aggregate ratings stay with the Reviews app hook home_review_feed |
| testimonials | section_testimonials | shipped | 0 | semantic-rebuild |  | up to six quote slots with name, detail, photo and 1-5 stars; testimonials_layout grid (scroll-snap row on mobile) or single |
| ugc | section_testimonials | shipped | 0 | composed-asset |  | UGC grids usually export as a composed asset. Testimonials renders only items with a quote; an image-only customer-photo grid has no Spark section yet, so in sections.json clear the inferred spark_section, set roster_status to unmapped and point implementation_target.template at a partial named after the design section (or route a single photo to Image with Text), then record the missing section as its own divergence-ledger entry |
| media | section_press_logos | shipped | 0 | composed-asset |  | press/logo strips; semantic-rebuild when logos are live links |
| guarantee | section_cta_band | shipped | 0 | semantic-rebuild |  | Spark's roster has no guarantee banner; cta_band is the nearest roster entry, with cta_band_badge_image for the seal |
| bottomcta | section_cta_band | shipped | 0 | semantic-rebuild |  | closing band: heading, line, one button, optional badge and background image; no newsletter form |
| results | section_image_text | shipped | 0 | semantic-rebuild |  |  |
| beforeafter | section_image_text | shipped | 0 | composed-asset |  | before/after pairs usually export as one composed asset |
| science | section_image_text | shipped | 0 | semantic-rebuild |  |  |
| ingredients | section_image_text | shipped | 0 | semantic-rebuild |  |  |
| problemsolution | section_image_text | shipped | 0 | semantic-rebuild |  |  |
| nav | header | chrome | 0 | live-commerce-component |  |  |
| footer | footer | chrome | 0 | live-commerce-component |  |  |
| featured | section_featured_products | shipped | 0 | live-commerce-component | section_featured_product, section_featured_categories, section_on_sale |  |

## Resolution rules

- Unlisted families resolve to `unmapped` (never a guess).
- When a Spark name is listed only as an alternate, `family` reports the first roster row in file order that lists it.
- The table is advisory for the choice of target: a package author may pick a different roster section (for example an alternate) or leave a section `unmapped`, but `roster_status` must always agree with the roster's status for the chosen `spark_section`; the validator rejects contradictions.
- Both frame naming forms are accepted: `{family}{number}-{breakpoint}` and Spark's own `section_<name>-{breakpoint}`.

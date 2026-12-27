# Examples Gallery

Explore all **17 runnable examples** in `build123d-techdraw`—from WebGPU-shaded views, GPU Visibility-Buffer HLR, SDF smart layout, STEP AP242 PMI translation, and live interactive 3D HTML5 blueprints to production ISO mechanical drawings and multi-page booklets.

Regenerate every example locally with:

```bash
uv run python examples/generate_all.py
```

---

## GPU Shaders & 3D Interactive

<div class="td-gallery-grid" markdown>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/shaded_technical_views.svg#only-dark" alt="Shaded Technical Views">
    <img src="../assets/examples/shaded_technical_views_white.svg#only-light" alt="Shaded Technical Views">
  </div>
  <div class="td-gallery-body">
    <h3>Shaded Technical Views</h3>
    <p>Pump flange housing assembly pairing ISO first-angle orthographic wireframes with a 2×2 WebGPU shader gallery: Gooch + SSAO, Blueprint Shaded, BOM Part Colors, and X-Ray Inspection.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">WebGPU WGSL</span>
      <span class="td-badge">ViewStyle</span>
      <span class="td-badge">SSAO</span>
      <span class="td-badge">SVG + PDF</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/shaded_technical_views.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/gpu-acceleration/#shaded-vector-edge-technical-views">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/interactive_3d_blueprint.svg#only-dark" alt="Interactive 3D-in-2D Blueprint">
    <img src="../assets/examples/interactive_3d_blueprint_white.svg#only-light" alt="Interactive 3D-in-2D Blueprint">
  </div>
  <div class="td-gallery-body">
    <h3>Interactive 3D-in-2D HTML5 Blueprint</h3>
    <p>Flanged bearing housing assembly with ISO first-angle views, Section A-A, and BOM—exported to a zero-CDN self-contained HTML5 app with live WebGL2 orbit, section cut, and explode.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">WebGL2 HTML5</span>
      <span class="td-badge">Live Section Cut</span>
      <span class="td-badge">BOM Linking</span>
    </div>
    <div class="td-gallery-links">
      <a href="../assets/examples/interactive_3d_blueprint.html" target="_blank" rel="noopener">Launch Live 3D &#8599;</a>
      <a href="../user-guide/interactive-3d-html/">Embedded Demo &rarr;</a>
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/interactive_3d_blueprint.py" target="_blank" rel="noopener">Source &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/gpu_hlr_assembly.svg#only-dark" alt="GPU Visibility-Buffer HLR Assembly">
    <img src="../assets/examples/gpu_hlr_assembly_white.svg#only-light" alt="GPU Visibility-Buffer HLR Assembly">
  </div>
  <div class="td-gallery-body">
    <h3>GPU Visibility-Buffer HLR Assembly</h3>
    <p>Finned gearbox drive housing assembly (&gt;300 B-Rep faces) projected with the WebGPU depth + Face-ID visibility-buffer HLR engine into crisp vector SVG, PDF, and DXF with automated BOM.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">GPU HLR</span>
      <span class="td-badge">Vector Output</span>
      <span class="td-badge">Assembly BOM</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/gpu_hlr_assembly.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/gpu-acceleration/#gpu-visibility-buffer-hlr">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/sdf_smart_layout.svg#only-dark" alt="SDF Smart Layout CNC Hydraulic Manifold">
    <img src="../assets/examples/sdf_smart_layout_white.svg#only-light" alt="SDF Smart Layout CNC Hydraulic Manifold">
  </div>
  <div class="td-gallery-body">
    <h3>SDF / Jump-Flooding Smart Layout</h3>
    <p>L-shaped CNC hydraulic manifold annotated via 2D Euclidean Distance-Field (WebGPU JFA+1 / SciPy EDT) clearance placement for stacked dimensions, hole callouts, balloons, and leaders with 0 lint warnings.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">WGSL JFA+1</span>
      <span class="td-badge">SDF Placement</span>
      <span class="td-badge">0 Lint Issues</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/sdf_smart_layout.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../assets/examples/sdf_smart_layout_heatmap.png" target="_blank" rel="noopener">Clearance Heatmap &#8599;</a>
    </div>
  </div>
</div>

</div>

---

## Production Mechanical Drawings

<div class="td-gallery-grid" markdown>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/turned_shaft.svg#only-dark" alt="Turned Drive Spindle Half-Section Drawing">
    <img src="../assets/examples/turned_shaft_white.svg#only-light" alt="Turned Drive Spindle Half-Section Drawing">
  </div>
  <div class="td-gallery-body">
    <h3>Turned Drive Spindle (Half-Section &amp; DIN 509)</h3>
    <p>Turned &amp; shaft drafting mode (<code>TurnedPartLayout</code>): ISO 128-3 <code>HalfSectionView</code>, ISO 129-1 §5.2.3 <code>HalfDiameterDimension</code>s crossing the axis of symmetry, automated chamfer callouts, and DIN 509 relief undercuts.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Half-Section</span>
      <span class="td-badge">Half-Diameters</span>
      <span class="td-badge">DIN 509</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/turned_shaft.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/sheets-and-views/#half-section-views-turned-shaft-component-mode-iso-128-3-iso-129-1-din-509">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/sheet_metal_bracket.svg#only-dark" alt="Sheet Metal Bracket Flat Pattern Drawing">
    <img src="../assets/examples/sheet_metal_bracket_white.svg#only-light" alt="Sheet Metal Bracket Flat Pattern Drawing">
  </div>
  <div class="td-gallery-body">
    <h3>Sheet Metal Bracket (Flat Pattern &amp; Bend Schedule)</h3>
    <p>Automated B-Rep unfolding via <code>FlatPatternLayout</code> with UP/DOWN bend lines, DIN 6935 bend allowances, multi-type punch markers, bend/punch tables, and 1:1 CNC laser/punch DXF export.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Flat Pattern</span>
      <span class="td-badge">DIN 6935 K-Factor</span>
      <span class="td-badge">CNC DXF</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/sheet_metal_bracket.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/sheets-and-views/#sheet-metal-flat-patterns-flatpatternview-flatpatternlayout">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/precision_flange.svg#only-dark" alt="Precision Flange Drawing">
    <img src="../assets/examples/precision_flange_white.svg#only-light" alt="Precision Flange Drawing">
  </div>
  <div class="td-gallery-body">
    <h3>Precision Flange</h3>
    <p>Automated CAD feature recognition (<code>recognize_holes</code>, <code>recognize_bolt_circles</code>), PCD bolt circles, diameter/radial/angular/ordinate dimensions, thread &amp; hole callouts, and ISO 1302 surface finish.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Feature Recognition</span>
      <span class="td-badge">Ordinate Dims</span>
      <span class="td-badge">ISO 1302</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/precision_flange.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/advanced_views.svg#only-dark" alt="Advanced Views Drawing">
    <img src="../assets/examples/advanced_views_white.svg#only-light" alt="Advanced Views Drawing">
  </div>
  <div class="td-gallery-body">
    <h3>Advanced Views (Section, Detail, Auxiliary, Break)</h3>
    <p>Full ISO 128-3 specialized views: <code>SectionView</code> with cutting line, magnified <code>DetailView</code> with chamfer callout, <code>AuxiliaryView</code> on an inclined face, and zigzag broken view.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Section View</span>
      <span class="td-badge">Detail View</span>
      <span class="td-badge">Auxiliary &amp; Break</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/advanced_views.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/stepped_bracket.svg#only-dark" alt="Stepped Bracket Blueprint">
    <img src="../assets/examples/stepped_bracket_white.svg#only-light" alt="Stepped Bracket Blueprint">
  </div>
  <div class="td-gallery-body">
    <h3>Stepped Bracket (GD&amp;T &amp; Tolerances)</h3>
    <p>Detailed mechanical blueprint featuring ISO 1101 GD&amp;T Feature Control Frames, datum symbols, hole tolerance callouts, centermarks, and ISO 5457 borders.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">ISO 1101 GD&amp;T</span>
      <span class="td-badge">Tolerances</span>
      <span class="td-badge">ISO 5457</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/stepped_bracket.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/assembly_drawing.svg#only-dark" alt="Assembly BOM Drawing">
    <img src="../assets/examples/assembly_drawing_white.svg#only-light" alt="Assembly BOM Drawing">
  </div>
  <div class="td-gallery-body">
    <h3>Assembly BOM &amp; Balloons</h3>
    <p>Recursive multi-component assembly discovery generating a structured ISO Bill of Materials table and radiating balloon callouts on the isometric view.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Auto BOM</span>
      <span class="td-badge">Balloons</span>
      <span class="td-badge">Multi-View</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/assembly_bom.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/welded_frame_booklet.svg#only-dark" alt="Welded Frame Booklet">
    <img src="../assets/examples/welded_frame_booklet_white.svg#only-light" alt="Welded Frame Booklet">
  </div>
  <div class="td-gallery-body">
    <h3>Welded Frame Booklet</h3>
    <p>Multi-page <code>DrawingBooklet</code> with PDF bookmarks, ISO 2553 welding symbols, process step badges, custom tables, cards, and chain/baseline dimension groups.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">DrawingBooklet</span>
      <span class="td-badge">ISO 2553 Welds</span>
      <span class="td-badge">Chain / Baseline</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/welded_frame_booklet.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/quickstart_enclosure.svg#only-dark" alt="Quickstart Enclosure Base">
    <img src="../assets/examples/quickstart_enclosure_white.svg#only-light" alt="Quickstart Enclosure Base">
  </div>
  <div class="td-gallery-body">
    <h3>Quickstart Enclosure Base</h3>
    <p>Minimal 30-second example demonstrating <code>add_standard_multiview</code> with automatic ISO 5455 scale selection and overall envelope dimensions.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Quickstart</span>
      <span class="td-badge">Auto-Scale</span>
      <span class="td-badge">First-Angle ISO</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/quickstart_enclosure.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/builder_mode_bracket.svg#only-dark" alt="Builder Mode Bracket">
    <img src="../assets/examples/builder_mode_bracket_white.svg#only-light" alt="Builder Mode Bracket">
  </div>
  <div class="td-gallery-body">
    <h3>Builder Mode Bracket</h3>
    <p>Declarative context-manager API (<code>with BuildDrawing(...)</code>, <code>with FrontView(...)</code>) with direct 3D topological selection for GD&amp;T and linear dimensions.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Builder Mode</span>
      <span class="td-badge">3D Anchors</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/builder_mode_bracket.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/custom_title_block_template.svg#only-dark" alt="Custom Corporate Title Block Template">
    <img src="../assets/examples/custom_title_block_template_white.svg#only-light" alt="Custom Corporate Title Block Template">
  </div>
  <div class="td-gallery-body">
    <h3>Custom Corporate Title Block Template</h3>
    <p>Branded A3 SVG corporate template loaded via <code>SheetTemplate.from_svg</code> with theme-adapted frame lines, preserved brand emblem colors, dynamic <code>${...}</code> placeholders, and an ISO 5456-2 projection slot.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">SheetTemplate</span>
      <span class="td-badge">SVG / DXF</span>
      <span class="td-badge">Placeholders</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/custom_title_block_template.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/sheets-and-views/#custom-corporate-title-blocks-sheet-templates">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/algebraic_mode_bracket.svg#only-dark" alt="Algebraic Mode Bracket">
    <img src="../assets/examples/algebraic_mode_bracket_white.svg#only-light" alt="Algebraic Mode Bracket">
  </div>
  <div class="td-gallery-body">
    <h3>Algebraic Mode Bracket</h3>
    <p>Functional operator composition (<code>sheet += [front, top, iso]</code>, <code>align_to</code> view chaining) with <code>TitleBlock</code>, <code>GeneralNotes</code>, <code>Revision</code>, and topological annotations.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">Algebraic Mode</span>
      <span class="td-badge">align_to</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/algebraic_mode_bracket.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/machined_housing_features.svg#only-dark" alt="Machined Housing Features">
    <img src="../assets/examples/machined_housing_features_white.svg#only-light" alt="Machined Housing Features">
  </div>
  <div class="td-gallery-body">
    <h3>Machined Housing Features</h3>
    <p>Unified B-Rep Attributed Adjacency Graph (AAG) feature recognition (<code>recognize_features()</code>) detecting blind filleted pockets, obround &amp; open channel slots, hub keyways, external prismatic bosses, stiffening gusset ribs, and mounting bores with SDF canonical auto-dimensioning.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">B-Rep AAG</span>
      <span class="td-badge">Auto-Dimension</span>
      <span class="td-badge">SDF Layout</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/machined_housing_features.py" target="_blank" rel="noopener">Source Script &#8599;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/step_ap242_pmi.svg#only-dark" alt="STEP AP242 PMI Locating Plate">
    <img src="../assets/examples/step_ap242_pmi_white.svg#only-light" alt="STEP AP242 PMI Locating Plate">
  </div>
  <div class="td-gallery-body">
    <h3>STEP AP242 PMI Translation</h3>
    <p>Single-transfer OCCT XCAF ingestion (<code>read_step_pmi()</code>) reading embedded datums, ISO 286 fits (<code>⌀12 H7</code>), linear/angular tolerances, boxed TED &amp; reference dims, GD&amp;T frames, and graphic-only tessellated presentation fallback (<code>GetPresentation()</code>) directly from STEP AP242 and projecting them onto ISO first-angle views via <code>ProjectPmi</code> with 0 lint issues.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">STEP AP242</span>
      <span class="td-badge">XCAF PMI</span>
      <span class="td-badge">0 Lint Issues</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/step_ap242_pmi.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/step-pmi/">User Guide &rarr;</a>
    </div>
  </div>
</div>

<div class="td-gallery-card">
  <div class="td-gallery-media">
    <img src="../assets/examples/composite_gdt_fixture.svg#only-dark" alt="Composite GD&T Fixture Plate">
    <img src="../assets/examples/composite_gdt_fixture_white.svg#only-light" alt="Composite GD&T Fixture Plate">
  </div>
  <div class="td-gallery-body">
    <h3>Composite GD&amp;T &amp; Datum Targets</h3>
    <p>ISO 1101 / ISO 5459 fixture plate featuring a composite two-tier position frame (<code>FeatureControlFrameTier</code>), a stacked position + perpendicularity frame, compound datums with cell modifiers (<code>B-C Ⓜ</code>, <code>D Ⓛ</code> via <code>DatumRef</code>), and circular, rectangular, and point <code>DatumTarget</code> frames with 0 lint issues.</p>
    <div class="td-gallery-meta">
      <span class="td-badge">ISO 1101</span>
      <span class="td-badge">ISO 5459</span>
      <span class="td-badge">Composite FCF</span>
    </div>
    <div class="td-gallery-links">
      <a href="https://github.com/szubster/build123d-techdraw/blob/main/examples/composite_gdt_fixture.py" target="_blank" rel="noopener">Source Script &#8599;</a>
      <a href="../user-guide/gdt-and-symbols/">User Guide &rarr;</a>
    </div>
  </div>
</div>

</div>

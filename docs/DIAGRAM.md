# PlantUML diagram guidelines

- Use PlantUML for sequence, entity-relationship, component, and other design
  diagrams. Keep labels, notes, and legends in English, and show only the
  components or entities relevant to the task.
- Choose diagram types to match what the reader needs to understand about the
  design or the reported work. Use the selection reference below when several
  views would help explain different aspects of the same task.
- Embed each diagram exactly once, directly in the Markdown body, as a single
  visible `plantuml` fenced code block. Include the complete source and the
  appropriate start/end markers for its type (usually `@startuml` and `@enduml`).
  Omit separate image previews and collapsible `PlantUML source` sections.
  The block must render without external source includes or machine-specific
  absolute paths. Store any optional supporting files in the task's artifact
  directory.
- Give every diagram a stable ID within its document: `D001`, `D002`, and
  so on. Put the ID and a short descriptive title immediately above the diagram,
  with a matching Markdown anchor such as `<a id="d001"></a>`. Use the document ID
  plus diagram ID for cross-document references, for example `DS-002 / D004`.
  When first numbering a document, assign IDs in reading order. Later additions
  take the next unused ID; do not renumber existing diagrams or reuse retired IDs.
- **Sequence diagrams:** use PlantUML participants, messages, and `alt`, `opt`,
  `loop`, or `group` blocks for network calls and interactions between components.
  Include important failure and retry paths where they affect the design.
- **Entity-relationship diagrams:** use when they clarify database schema changes.
  Use PlantUML Information Engineering notation with `entity` declarations and
  crow's-foot relationships. Show relevant primary and foreign keys, relationships,
  and cardinalities. Distinguish enforced foreign keys from logical or historical
  references, and existing entities from additions; the full schema is not required.
- **Component diagrams:** use PlantUML components or labeled rectangles, with
  packages or nodes for boundaries, to show responsibilities and communication
  paths. Include a legend explaining different line styles.
- Clearly distinguish functionality added by the task from pre-existing behavior.
  In sequence diagrams, use light-blue groups such as
  `group#DBEAFE #EFF6FF DS-NNN additions`; leave existing behavior unshaded.
  Use light-blue fills for added entities or components in other diagram types,
  with dark text and a short legend.
- Validate diagram syntax and inspect rendered output using the target viewer's
  PlantUML version before reporting completion.

## Layout and PyCharm compatibility

- Use `!pragma layout smetana` for component, deployment, and ER diagrams. Choose
  one reading direction for the main flow and use directional arrows such as
  `-down->` or `-right->` to keep related components aligned. Use straight,
  non-crossing connections where possible and place secondary flows to the side.
  [Component diagram example](specs/ai-debate-judge.md#d001).
- Use PlantUML's native sequence layout. Declare participants in the order that
  makes the main interaction easy to follow.
- Avoid `!pragma layout elk` in workspace Markdown. The PlantUML 1.2023.10 JAR used
  by PyCharm Markdown Preview lacks the ELK classes needed to render it.
- Check the rendered diagram in the intended viewer or with the same PlantUML
  JAR. Verify that arrowheads and labels are legible and that lines do not cross
  labels or group headings.

## PlantUML diagram selection reference

| Type | What it shows | Example in this project |
|---|---|---|
| Sequence | Messages between participants in time order | Gateway fetch, server commit, and ACK |
| Component | Responsibilities, boundaries, and dependencies | Gateway, model proxy, SMG router, and vLLM worker |
| State | Object states and transitions | Usage batch accumulation, persistence, server commit, and deletion after ACK |
| Activity | Algorithm steps, conditions, loops, and parallel paths | Batch validation, deduplication, commit, or rollback |
| Deployment | Placement of processes, containers, and nodes | Gateway VM, dstack Server, database, and GPU service replica |
| Class | Classes, interfaces, and structural relationships | `MeteringCollector`, checkpoint store, and Gateway client |
| Object | Concrete instances and their links at a point in time | One Gateway, two replicas, and their pending batches |
| Use case | Actors and the actions available to them | User invokes a model; administrator registers a service |
| Timing | State or signal changes against a time axis | Minute boundaries, 15-second polling, and ACK delays |
| ER / Information Engineering | Entities, attributes, keys, and cardinalities | `usage_batches` and `usage_counters` |
| Network | Networks, nodes, and connections | Subnets, Gateway, server, and private connections |
| Gantt | Tasks, schedules, and dependencies | Implementation and validation milestones |

Other available forms include mind maps, WBS work hierarchies, Salt UI wireframes,
ArchiMate architecture views, chronology diagrams, file trees, JSON/YAML
visualizations, and EBNF/regular-expression diagrams. Apply the same relevance
rule to these forms and verify support in the target renderer version.
See the [official PlantUML diagram catalog](https://plantuml.com/).

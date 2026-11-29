**Edit:** runs `nestEffects` over the filtered rows, drops nested ids from the top level, and renders each row's effect rows after it inside `NestedActivity.Provider`

**Why:** a step's effect rows (state, assignee) read as indented lines under the step that caused them

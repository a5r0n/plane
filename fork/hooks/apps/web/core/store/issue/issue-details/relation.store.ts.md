**Edit:** `fetchRelations` hands the list to `blocksStore.take`; `getRelationCountByIssueId` adds `blocksStore.count`

**Why:** step blocks share the relations list with whole-item ones; upstream would show each as a plain relation, and hide the panel on an item with only step blocks

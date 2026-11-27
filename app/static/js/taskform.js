// Shared create/edit task dialog, used by Execution, Campaigns and Diagnose & decide.
import { api } from './api.js';
import { state, dataChanged } from './state.js';
import { formDialog, toast, D } from './ui.js';

export const TASK_STATUSES = [['todo', 'To do'], ['in_progress', 'In progress'], ['blocked', 'Blocked'], ['done', 'Done']];
export const PRIORITIES = [['P0', 'P0 (now)'], ['P1', 'P1 (this week)'], ['P2', 'P2 (later)']];

function owners() {
  const o = new Set(state.meta?.owners?.map(x => typeof x === 'string' ? x : x.owner_name) || []);
  (state.meta?.campaigns || []).forEach(c => c.owner_name && o.add(c.owner_name));
  return [...o].filter(Boolean).sort();
}

/** Open the task dialog. task = existing task (edit) or a prefill object (create). Returns saved task or null. */
export async function taskDialog(task = {}, { lead = '' } = {}) {
  const editing = task.id !== undefined && task.id !== null;
  const camps = [['', 'No campaign'], ...(state.meta?.campaigns || []).map(c => [c.campaign_id, `${c.campaign_name} (${c.campaign_id})`])];
  const own = owners();
  const fields = [
    { name: 'title', label: 'Title', required: true, value: task.title, full: true },
    { name: 'description', label: 'Description', type: 'textarea', value: task.description, full: true },
    { name: 'owner_name', label: 'Owner', type: 'select', options: [['', 'Unassigned'], ...own.map(o => [o, o]), ...(task.owner_name && !own.includes(task.owner_name) ? [[task.owner_name, task.owner_name]] : [])], value: task.owner_name },
    { name: 'due_date', label: 'Deadline', type: 'date', value: task.due_date ? String(task.due_date).slice(0, 10) : D.add(state.asOf, 7) },
    { name: 'priority', label: 'Priority', type: 'select', options: PRIORITIES, value: task.priority || 'P1' },
    { name: 'status', label: 'Status', type: 'select', options: TASK_STATUSES, value: task.status || 'todo' },
    { name: 'campaign_id', label: 'Campaign', type: 'select', options: camps, value: task.campaign_id || '' },
    { name: 'linked_insight', label: 'Linked insight', hint: 'optional', value: task.linked_insight },
  ];
  return formDialog({
    title: editing ? 'Edit task' : 'Create task',
    lead,
    fields,
    submit: editing ? 'Save task' : 'Create task',
    onSubmit: async (v) => {
      const body = { ...v };
      if (!editing) body.source = task.source || 'manual';
      const saved = editing ? await api.patch(`/api/tasks/${task.id}`, body) : await api.post('/api/tasks', body);
      toast(editing ? 'Task saved' : 'Task created');
      dataChanged('tasks');
      return saved;
    },
  });
}

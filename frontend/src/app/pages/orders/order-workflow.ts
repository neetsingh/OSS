export interface WorkflowStep {
  tier: string;
  title: string;
  description: string;
  codes: string[];
  service: string;
}

export function displayEventTier(tier: string): string {
  return tier === 'ACTIVATION' ? 'activation_stub' : tier;
}

export function displayServiceName(service: string): string {
  return service === 'oss-activation-simulator'
    ? 'activation_stub (recorded: oss-activation-simulator)'
    : service;
}

export const ORDER_WORKFLOW_STEPS: WorkflowStep[] = [
  { tier: 'API', title: 'Accept order', description: 'Validate the partner and persist the service order.', codes: ['order.accepted'], service: 'oss-api' },
  { tier: 'DATABASE', title: 'Stage the outbox event', description: 'Store the submission event in the order transaction.', codes: ['outbox.staged'], service: 'oss-api' },
  { tier: 'KAFKA', title: 'Deliver to the topic', description: 'The relay publishes to Kafka and receives a broker acknowledgement.', codes: ['broker.confirmed'], service: 'oss-order-relay' },
  { tier: 'ORCHESTRATOR', title: 'Claim the order', description: 'A worker claims the order for processing.', codes: ['order.claimed', 'order.resumed'], service: 'oss-order-orchestrator' },
  { tier: 'activation_stub', title: 'Simulate network provisioning', description: 'The activation stub records an illustrative result; no network is provisioned.', codes: ['activation.completed'], service: 'activation_stub' },
  { tier: 'INVENTORY', title: 'Record service', description: 'Store the configured service; connectivity remains unknown.', codes: ['inventory.created'], service: 'oss-order-orchestrator' }
];

export const ACTIVATION_TIMELINE_STEPS: WorkflowStep[] = [
  { tier: 'PREPARE', title: 'Prepare order intent', description: 'Prepare the activation order and its expected service attributes.', codes: [], service: '' },
  ...ORDER_WORKFLOW_STEPS
];

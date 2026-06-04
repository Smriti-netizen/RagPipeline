-- ACME Corp Enterprise Database Schema and Sample Data
-- Department: Engineering / Operations | Clearance: Level 2

CREATE TABLE departments (
    dept_id INTEGER PRIMARY KEY,
    dept_name VARCHAR(50) NOT NULL,
    dept_head VARCHAR(100),
    budget_usd DECIMAL(12,2),
    headcount INTEGER
);

INSERT INTO departments VALUES (1, 'Engineering', 'Kevin Zhang', 18500000.00, 42);
INSERT INTO departments VALUES (2, 'HR', 'Alice Chen', 5800000.00, 8);
INSERT INTO departments VALUES (3, 'Finance', 'Robert Taylor', 3500000.00, 6);
INSERT INTO departments VALUES (4, 'Security', 'Nadia Volkov', 4200000.00, 5);
INSERT INTO departments VALUES (5, 'Sales', 'Emily Clark', 12300000.00, 15);
INSERT INTO departments VALUES (6, 'Operations', 'Thomas Wright', 3900000.00, 7);
INSERT INTO departments VALUES (7, 'Legal', 'Jennifer Wu', 3500000.00, 4);
INSERT INTO departments VALUES (8, 'Executive', 'Christopher Reed', NULL, 3);

CREATE TABLE service_catalog (
    service_id VARCHAR(20) PRIMARY KEY,
    service_name VARCHAR(100) NOT NULL,
    owner_dept VARCHAR(50),
    tier VARCHAR(10),
    status VARCHAR(20),
    slo_availability DECIMAL(5,2),
    monthly_cost_usd DECIMAL(10,2)
);

INSERT INTO service_catalog VALUES ('SVC-001', 'User Service', 'Engineering', 'Tier-1', 'active', 99.95, 4200.00);
INSERT INTO service_catalog VALUES ('SVC-002', 'Order Service', 'Engineering', 'Tier-1', 'active', 99.95, 6800.00);
INSERT INTO service_catalog VALUES ('SVC-003', 'Payment Service', 'Engineering', 'Tier-1', 'active', 99.99, 8500.00);
INSERT INTO service_catalog VALUES ('SVC-004', 'Notification Service', 'Engineering', 'Tier-2', 'active', 99.90, 2100.00);
INSERT INTO service_catalog VALUES ('SVC-005', 'Analytics Service', 'Engineering', 'Tier-2', 'active', 99.80, 12400.00);
INSERT INTO service_catalog VALUES ('SVC-006', 'Search Service', 'Engineering', 'Tier-2', 'active', 99.90, 5600.00);
INSERT INTO service_catalog VALUES ('SVC-007', 'ML Recommendation', 'Engineering', 'Tier-3', 'beta', 99.50, 18200.00);
INSERT INTO service_catalog VALUES ('SVC-008', 'API Gateway', 'Engineering', 'Tier-1', 'active', 99.99, 3400.00);
INSERT INTO service_catalog VALUES ('SVC-009', 'CI/CD Pipeline', 'Engineering', 'Tier-2', 'active', 99.80, 2800.00);
INSERT INTO service_catalog VALUES ('SVC-010', 'SIEM Platform', 'Security', 'Tier-1', 'active', 99.95, 7500.00);

CREATE TABLE incident_log (
    incident_id VARCHAR(20) PRIMARY KEY,
    severity VARCHAR(5),
    service_id VARCHAR(20),
    title VARCHAR(200),
    opened_at TIMESTAMP,
    resolved_at TIMESTAMP,
    root_cause TEXT,
    ttd_minutes INTEGER,
    ttr_minutes INTEGER,
    owner VARCHAR(100)
);

INSERT INTO incident_log VALUES ('INC-2401', 'P1', 'SVC-008', 'API Gateway total outage', '2024-03-03 14:12:00', '2024-03-03 14:59:00', 'Misconfigured rate limit rule in Kong', 2, 47, 'James Wilson');
INSERT INTO incident_log VALUES ('INC-2402', 'P2', 'SVC-005', 'Analytics pipeline lag >2h', '2024-03-10 09:30:00', '2024-03-10 11:15:00', 'Kafka consumer group rebalance storm', 15, 105, 'Raj Krishnan');
INSERT INTO incident_log VALUES ('INC-2403', 'P3', 'SVC-006', 'Search index stale for 4h', '2024-03-15 06:00:00', '2024-03-15 10:20:00', 'Elasticsearch reindex job failed silently', 45, 260, 'John Doe');
INSERT INTO incident_log VALUES ('INC-2404', 'P2', 'SVC-003', 'Payment webhook delivery delays', '2024-03-22 16:45:00', '2024-03-22 18:30:00', 'Stripe webhook queue backlog during flash sale', 10, 105, 'Bob Martinez');
INSERT INTO incident_log VALUES ('INC-2405', 'P1', 'SVC-001', 'User auth failures across all clients', '2024-02-18 08:00:00', '2024-02-18 08:22:00', 'Okta certificate rotation missed in user-service config', 3, 22, 'Kevin Zhang');
INSERT INTO incident_log VALUES ('INC-2406', 'P3', 'SVC-009', 'CI builds failing on self-hosted runner', '2024-02-25 13:00:00', '2024-02-25 14:30:00', 'Disk space exhaustion on runner-03', 30, 90, 'James Wilson');

-- Local Docker initialization only. Business tables are created exclusively by Alembic.
CREATE DATABASE IF NOT EXISTS agentfridge_test
    CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
GRANT ALL PRIVILEGES ON agentfridge_test.* TO 'agentfridge'@'%';

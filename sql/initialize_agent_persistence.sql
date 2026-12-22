-- LangGraph 对话存储初装，适用于 langgraph-checkpoint-mysql 3.0.0、MySQL 8.0.19+ 或 8.4。
-- DBA 请先确认当前应用库中以下六张表全部缺失，再使用遇错即停的客户端完整执行。
-- 表已存在或执行中断时，先核对实际结构和版本记录。此脚本仅用于初装。

CREATE TABLE `checkpoints` (
    `thread_id` VARCHAR(150) NOT NULL,
    `checkpoint_ns` VARCHAR(2000) NOT NULL DEFAULT '',
    `checkpoint_id` VARCHAR(150) NOT NULL,
    `parent_checkpoint_id` VARCHAR(150) DEFAULT NULL,
    `type` VARCHAR(150) DEFAULT NULL,
    `checkpoint` JSON NOT NULL,
    `metadata` JSON NOT NULL DEFAULT (JSON_OBJECT()),
    `checkpoint_ns_hash` BINARY(16) NOT NULL,
    PRIMARY KEY (`thread_id`, `checkpoint_ns_hash`, `checkpoint_id`),
    KEY `checkpoints_thread_id_idx` (`thread_id`),
    KEY `checkpoints_checkpoint_id_idx` (`checkpoint_id`)
);

CREATE TABLE `checkpoint_blobs` (
    `thread_id` VARCHAR(150) NOT NULL,
    `checkpoint_ns` VARCHAR(2000) NOT NULL DEFAULT '',
    -- 和 SDK 的 JSON_TABLE 虚拟列一样，显式选用 utf8mb4，采用该字符集的默认排序规则。
    `channel` VARCHAR(150) CHARACTER SET utf8mb4 NOT NULL DEFAULT '' COMMENT '检查点数据通道名称',
    `version` VARCHAR(150) NOT NULL,
    `type` VARCHAR(150) NOT NULL,
    `blob` LONGBLOB,
    `checkpoint_ns_hash` BINARY(16) NOT NULL,
    PRIMARY KEY (`thread_id`, `checkpoint_ns_hash`, `channel`, `version`),
    KEY `checkpoint_blobs_thread_id_idx` (`thread_id`)
);

CREATE TABLE `checkpoint_writes` (
    `thread_id` VARCHAR(150) NOT NULL,
    `checkpoint_ns` VARCHAR(2000) NOT NULL DEFAULT '',
    `checkpoint_id` VARCHAR(150) NOT NULL,
    `task_id` VARCHAR(150) NOT NULL,
    `idx` INT NOT NULL,
    `channel` VARCHAR(150) NOT NULL,
    `type` VARCHAR(150) DEFAULT NULL,
    `blob` LONGBLOB NOT NULL,
    `checkpoint_ns_hash` BINARY(16) NOT NULL,
    `task_path` VARCHAR(2000) NOT NULL DEFAULT '',
    PRIMARY KEY (`thread_id`, `checkpoint_ns_hash`, `checkpoint_id`, `task_id`, `idx`),
    KEY `checkpoint_writes_thread_id_idx` (`thread_id`)
);

CREATE TABLE `store` (
    `prefix` VARCHAR(500) NOT NULL,
    `key` VARCHAR(150) NOT NULL,
    `value` JSON NOT NULL,
    `created_at` TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`prefix`, `key`),
    KEY `store_prefix_idx` (`prefix`) USING BTREE
);

CREATE TABLE `checkpoint_migrations` (
    `v` INT NOT NULL,
    PRIMARY KEY (`v`)
);

CREATE TABLE `store_migrations` (
    `v` INT NOT NULL,
    PRIMARY KEY (`v`)
);

-- SDK 3.0.0 的初始版本数据，供现有 API 按完整版本序列检查新库就绪状态。
INSERT INTO `checkpoint_migrations` (`v`) VALUES
    (0), (1), (2), (3), (4), (5), (6), (7), (8), (9), (10),
    (11), (12), (13), (14), (15), (16), (17), (18), (19), (20), (21);

INSERT INTO `store_migrations` (`v`) VALUES (0), (1);

-- MIT License
--
-- Copyright (c) 2024 Theodore Ni
--
-- Permission is hereby granted, free of charge, to any person obtaining a copy
-- of this software and associated documentation files (the "Software"), to deal
-- in the Software without restriction, including without limitation the rights
-- to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
-- copies of the Software, and to permit persons to whom the Software is
-- furnished to do so, subject to the following conditions:
--
-- The above copyright notice and this permission notice shall be included in all
-- copies or substantial portions of the Software.
--
-- THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
-- IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
-- FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
-- AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
-- LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
-- OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
-- SOFTWARE.

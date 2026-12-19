# CloudWatch Monitoring, Metrics, & Incident Alarms

resource "aws_sns_topic" "alerts" {
  name = "${var.environment}-erp-alerts"
}

resource "aws_sns_topic_subscription" "email_sub" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# 1. RDS CPU Utilization Alarm (> 80% for 5 mins)
resource "aws_cloudwatch_metric_alarm" "rds_high_cpu" {
  alarm_name          = "${var.environment}-rds-high-cpu"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  alarm_description   = "RDS PostgreSQL CPU utilization exceeds 80%"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgresql.identifier
  }
}

# 2. RDS Free Storage Space Alarm (< 10GB)
resource "aws_cloudwatch_metric_alarm" "rds_low_storage" {
  alarm_name          = "${var.environment}-rds-low-storage"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 10737418240 # 10 GB in bytes
  alarm_description   = "RDS PostgreSQL free disk storage dropped below 10GB"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgresql.identifier
  }
}

# 3. ALB 5XX Error Rate Alarm (> 10 errors in 1 minute)
resource "aws_cloudwatch_metric_alarm" "alb_high_5xx" {
  alarm_name          = "${var.environment}-alb-high-5xx"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "HTTPCode_Target_5XX_Count"
  namespace           = "AWS/ApplicationELB"
  period              = 60
  statistic           = "Sum"
  threshold           = 10
  alarm_description   = "ALB target 5XX errors exceed 10 in 60 seconds"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    LoadBalancer = aws_lb.main_alb.arn_suffix
  }
}

# 4. ALB Target Response Latency Alarm (> 1.5 seconds)
resource "aws_cloudwatch_metric_alarm" "alb_high_latency" {
  alarm_name          = "${var.environment}-alb-high-latency"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TargetResponseTime"
  namespace           = "AWS/ApplicationELB"
  period              = 60
  statistic           = "Average"
  threshold           = 1.5
  alarm_description   = "Average ALB response latency exceeds 1.5 seconds"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    LoadBalancer = aws_lb.main_alb.arn_suffix
  }
}

# 5. ElastiCache Redis High Memory Usage Alarm (> 85%)
resource "aws_cloudwatch_metric_alarm" "redis_high_memory" {
  alarm_name          = "${var.environment}-redis-high-memory"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "DatabaseMemoryUsagePercentage"
  namespace           = "AWS/ElastiCache"
  period              = 300
  statistic           = "Average"
  threshold           = 85
  alarm_description   = "Redis memory usage exceeds 85%"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    CacheClusterId = "${aws_elasticache_replication_group.redis.id}-001"
  }
}

# 6. API Application Error Rate Alarm (5xx / ERROR logs)
resource "aws_cloudwatch_log_metric_filter" "api_errors" {
  name           = "${var.environment}-api-error-count"
  pattern        = "ERROR"
  log_group_name = aws_cloudwatch_log_group.ecs_api.name

  metric_transformation {
    name      = "ApiErrorCount"
    namespace = "AgenticERP/${var.environment}"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "api_errors_alarm" {
  alarm_name          = "${var.environment}-api-errors"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApiErrorCount"
  namespace           = "AgenticERP/${var.environment}"
  period              = 60
  statistic           = "Sum"
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_description   = "API logged more than 5 ERROR entries in 60 seconds"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# 7. Celery Worker Failed Jobs Alarm
resource "aws_cloudwatch_log_metric_filter" "worker_failed_jobs" {
  name           = "${var.environment}-worker-failed-jobs"
  pattern        = "?ERROR ?\"Task\" ?\"raised unexpected\""
  log_group_name = aws_cloudwatch_log_group.ecs_worker.name

  metric_transformation {
    name      = "WorkerFailedJobs"
    namespace = "AgenticERP/${var.environment}"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "worker_failed_jobs_alarm" {
  alarm_name          = "${var.environment}-worker-failed-jobs"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "WorkerFailedJobs"
  namespace           = "AgenticERP/${var.environment}"
  period              = 300
  statistic           = "Sum"
  threshold           = 3
  treat_missing_data  = "notBreaching"
  alarm_description   = "Celery worker reported more than 3 job failures in 5 minutes"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# 8. Stopped Celery Beat Scheduler Alarm (0 running tasks in ECS beat service)
resource "aws_cloudwatch_metric_alarm" "beat_scheduler_stopped" {
  alarm_name          = "${var.environment}-beat-scheduler-stopped"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/ECS"
  period              = 60
  statistic           = "SampleCount"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_description   = "Celery Beat scheduler has stopped reporting metrics"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  dimensions = {
    ClusterName = aws_ecs_cluster.main.name
    ServiceName = "${var.environment}-erp-beat-service"
  }
}

# 9. High AI Cost Alarm (from structured usage logs)
resource "aws_cloudwatch_log_metric_filter" "high_ai_cost" {
  name           = "${var.environment}-ai-cost-usd"
  pattern        = "{ $.cost_usd > 0 }"
  log_group_name = aws_cloudwatch_log_group.ecs_api.name

  metric_transformation {
    name      = "AICostUSD"
    namespace = "AgenticERP/${var.environment}"
    value     = "$.cost_usd"
  }
}

resource "aws_cloudwatch_metric_alarm" "high_ai_cost_alarm" {
  alarm_name          = "${var.environment}-high-ai-cost"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "AICostUSD"
  namespace           = "AgenticERP/${var.environment}"
  period              = 3600
  statistic           = "Sum"
  threshold           = 50
  treat_missing_data  = "notBreaching"
  alarm_description   = "Hourly AI spend exceeded $50 USD"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

#!/bin/sh
# Runs inside LocalStack when it is ready: create the bucket, the evaluation queue and its DLQ.
set -e
awslocal s3 mb s3://qa-platform-local || true
DLQ_URL=$(awslocal sqs create-queue --queue-name eval-dlq --query QueueUrl --output text)
DLQ_ARN=$(awslocal sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)
awslocal sqs create-queue --queue-name eval-queue --attributes "{\"VisibilityTimeout\":\"120\",\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"$DLQ_ARN\\\",\\\"maxReceiveCount\\\":\\\"5\\\"}\"}"
echo "LocalStack resources ready"
